"""
MediaPipe-based gesture detection for rehabilitation gaming.
"""

import cv2
import mediapipe as mp
import numpy as np
from typing import Optional, List, Tuple
import logging
import os
import time

from core.latency import LOG as LATENCY_LOG, now_ns

logger = logging.getLogger(__name__)

# Which MediaPipe models run on each frame:
#   pose_face (default) - Pose-lite every frame; FaceMesh only while mouth_open is mapped
#   holistic            - previous behaviour: Holistic (pose + face + hands) every frame
# Roll back without a code change:
#   sudo systemctl set-environment PLAYABLE_VISION_MODEL=holistic && sudo systemctl restart playable
VISION_MODEL = os.environ.get("PLAYABLE_VISION_MODEL", "pose_face").strip().lower()

# Hysteresis: a gesture turns ON when its measure passes the threshold, and only
# turns OFF again when it falls below RELEASE_RATIO x threshold. Stops the
# button toggling while the measure hovers around the threshold
# (2026-11-29: mouth_open toggled 145 times in 7 min with a single threshold).
RELEASE_RATIO = 0.6

# Range of motion (ROM) per movement, saved with every repetition (Ido, 2026-12-13).
# Measured in the 2-D camera image, so it is an estimate (compare with a goniometer):
#   elbow raise  - shoulder angle between the upper arm and the side of the body (degrees;
#                  arm down ~0-20, arm sideways 90, overhead ~180)
#   mouth open   - inner-lip gap as % of face height
#   shoulder shrug - height difference of the two shoulders as % of shoulder width
#   arm forward  - none (the camera's depth estimate is too noisy)
ROM_UNITS = {
    "left_elbow_raise": "deg", "right_elbow_raise": "deg",
    "mouth_open": "% face",
    "left_shoulder_shrug": "% shoulders", "right_shoulder_shrug": "% shoulders",
}
FRAME_W, FRAME_H = 640, 480   # landmarks are normalized to the frame: undo it for angles
# MediaPipe Pose landmark numbers
_LS, _RS, _LE, _RE, _LH, _RH = 11, 12, 13, 14, 23, 24


def compute_rom(gesture: str, pose, face) -> Optional[float]:
    """ROM value of one movement in one frame, or None (no landmarks / no ROM for it)."""
    import math
    try:
        if gesture in ("left_elbow_raise", "right_elbow_raise"):
            if pose is None:
                return None
            lm = pose.landmark
            s, e, h = ((lm[_LS], lm[_LE], lm[_LH]) if gesture.startswith("left")
                       else (lm[_RS], lm[_RE], lm[_RH]))
            v1 = ((e.x - s.x) * FRAME_W, (e.y - s.y) * FRAME_H)   # shoulder -> elbow
            v2 = ((h.x - s.x) * FRAME_W, (h.y - s.y) * FRAME_H)   # shoulder -> hip
            n1, n2 = math.hypot(*v1), math.hypot(*v2)
            if n1 < 1e-6 or n2 < 1e-6:
                return None
            cos = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
            return round(math.degrees(math.acos(cos)), 1)
        if gesture == "mouth_open":
            r = GestureDetector.mouth_ratio(face)
            return round(100 * r, 1) if r is not None else None
        if gesture in ("left_shoulder_shrug", "right_shoulder_shrug"):
            if pose is None:
                return None
            ls, rs = pose.landmark[_LS], pose.landmark[_RS]
            width = math.hypot((ls.x - rs.x) * FRAME_W, (ls.y - rs.y) * FRAME_H)
            if width < 1e-6:
                return None
            diff = (rs.y - ls.y) if gesture.startswith("left") else (ls.y - rs.y)
            return round(100 * diff * FRAME_H / width, 1)
    except (IndexError, AttributeError, TypeError):
        return None
    return None


class GestureDetector:
    """Detects body movements using MediaPipe Pose."""

    def __init__(self, camera_index: int = 0):
        """
        Initialize gesture detector with camera and MediaPipe Pose.

        Args:
            camera_index: Camera number passed to Picamera2 (0 for the first camera)
        """
        # Initialize Picamera2 (Pi Camera Module via libcamera)
        try:
            from picamera2 import Picamera2
            self._picam = Picamera2(camera_num=camera_index)
            config = self._picam.create_preview_configuration(
                main={"size": (640, 480), "format": "RGB888"}
            )
            self._picam.configure(config)
            self._picam.start()
            self._camera_started = True
        except Exception as e:
            raise RuntimeError(f"Failed to open camera {camera_index}: {e}")

        # Camera Module 3 (IMX708) has autofocus, but libcamera leaves it off by
        # default, so the lens sat at a fixed position and the patient was blurry.
        # Continuous AF keeps whoever is in front of the camera sharp.
        # Cameras without AF reject these controls; that is fine.
        try:
            from libcamera import controls
            self._picam.set_controls({
                "AfMode": controls.AfModeEnum.Continuous,
                "AfSpeed": controls.AfSpeedEnum.Fast,
            })
            logger.info("Camera autofocus: continuous")
        except Exception as e:
            logger.warning(f"Camera autofocus not enabled: {e}")

        # MediaPipe models. model_complexity=0 is fastest — important on the RPi5.
        self.mp_pose = mp.solutions.pose      # PoseLandmark enums and POSE_CONNECTIONS
        self.mp_drawing = mp.solutions.drawing_utils
        self.vision_model = VISION_MODEL if VISION_MODEL in ("pose_face", "holistic") else "pose_face"
        self.holistic = None
        self.pose = None
        self.face_mesh = None
        if self.vision_model == "holistic":
            self.holistic = mp.solutions.holistic.Holistic(
                min_detection_confidence=0.5,
                min_tracking_confidence=0.5,
                model_complexity=0
            )
        else:
            self.pose = mp.solutions.pose.Pose(
                min_detection_confidence=0.5,
                min_tracking_confidence=0.5,
                model_complexity=0
            )
            # FaceMesh is created lazily, the first time mouth_open is mapped.
        # Set by detect_gestures(): run the face model only when a mapped gesture needs it.
        self.need_face = True
        logger.info(f"Vision model: {self.vision_model}")
        LATENCY_LOG.note("vision_model", self.vision_model)

        # State tracking
        self.previous_landmarks = None
        self.current_frame = None             # BGR, for OpenCV drawing / web feed
        self.current_landmarks = None         # pose landmarks (NormalizedLandmarkList)
        self.current_face_landmarks = None    # face mesh landmarks (468 points)
        self.last_frame_time = time.time()

        # Gestures currently ON (hysteresis state, see _hysteresis)
        self._gesture_on = set()
        # ROM of each mapped movement in the last frame (see compute_rom)
        self.rom = {}

        # Latency instrumentation (see core/latency.py)
        self.frame_id = 0
        self.last_timing = None
        self._last_sensor_ts = ""
        self._last_lens = ""

        # Detection thresholds
        self.thresholds = {
            'delta_threshold': 0.03,  # Speed of movement
            'raise_minimum': 0.10,    # Range of movement
            'shrug_minimum': 0.05,    # Shoulder height asymmetry for shrug
            'mouth_open_minimum': 0.10  # Inner-lip gap / face height (see mouth_ratio)
        }

    # ------------------------------------------------------------------
    # Frame capture helpers
    # ------------------------------------------------------------------

    def _capture_rgb(self) -> Optional[np.ndarray]:
        """
        Grab one frame from the camera.

        Returns:
            RGB numpy array (H x W x 3), or None on failure.
        """
        if not self._camera_started:
            return None
        try:
            # Same as capture_array(), but also gives us the frame metadata
            # (SensorTimestamp = exposure start) for latency measurement.
            request = self._picam.capture_request()
            try:
                frame = request.make_array("main")
                metadata = request.get_metadata()
                self._last_sensor_ts = metadata.get("SensorTimestamp", "")
                self._last_lens = metadata.get("LensPosition", "")
            finally:
                request.release()
            return frame
        except Exception:
            return None

    def _run_models(self, rgb_frame: np.ndarray):
        """
        Run the configured MediaPipe model(s) on one RGB frame.

        Returns:
            (pose_landmarks, face_landmarks); either may be None.
            Face landmarks are image-normalized in both modes, so the
            mouth_open threshold means the same thing in both.
        """
        if self.holistic is not None:
            results = self.holistic.process(rgb_frame)
            return results.pose_landmarks, results.face_landmarks

        pose_landmarks = self.pose.process(rgb_frame).pose_landmarks
        face_landmarks = None
        if self.need_face:
            if self.face_mesh is None:
                self.face_mesh = mp.solutions.face_mesh.FaceMesh(
                    max_num_faces=1,
                    refine_landmarks=False,
                    min_detection_confidence=0.5,
                    min_tracking_confidence=0.5
                )
            faces = self.face_mesh.process(rgb_frame).multi_face_landmarks
            face_landmarks = faces[0] if faces else None
        return pose_landmarks, face_landmarks

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def process_frame(self) -> Optional[mp.solutions.pose.PoseLandmark]:
        """
        Capture and process a single frame from the camera.

        Returns:
            Pose landmarks if detected, None otherwise
        """
        t_req = now_ns()
        rgb_frame = self._capture_rgb()
        if rgb_frame is None:
            self.last_timing = None
            return None
        t_cap = now_ns()
        self.frame_id += 1

        # Store BGR copy for OpenCV drawing / web feed
        self.current_frame = cv2.cvtColor(rgb_frame, cv2.COLOR_RGB2BGR)

        # Picamera2 delivers RGB888 — pass directly to MediaPipe (no conversion needed)
        pose_landmarks, face_landmarks = self._run_models(rgb_frame)
        self.last_timing = {
            "frame_id": self.frame_id,
            "sensor_ts_ns": self._last_sensor_ts,
            "t_req_ns": t_req,
            "t_cap_ns": t_cap,
            "t_inf_ns": now_ns(),
            "pose": 1 if pose_landmarks else 0,
            "face": (1 if face_landmarks else 0) if (self.need_face or self.holistic) else "",
            "lip_gap": (round(face_landmarks.landmark[14].y - face_landmarks.landmark[13].y, 4)
                        if face_landmarks else ""),
            "face_h": (round(face_landmarks.landmark[152].y - face_landmarks.landmark[10].y, 4)
                       if face_landmarks else ""),
            "lens": (round(self._last_lens, 2) if isinstance(self._last_lens, (int, float))
                     else ""),
        }

        # Always update face landmarks (may be None if face not visible)
        self.current_face_landmarks = face_landmarks

        if pose_landmarks:
            self.current_landmarks = pose_landmarks
            return pose_landmarks

        return None

    def calculate_landmark_delta(self, landmark_id: int) -> Optional[Tuple[float, float, float]]:
        """
        Calculate the change in position for a specific landmark.

        Args:
            landmark_id: MediaPipe landmark ID

        Returns:
            Tuple of (delta_x, delta_y, delta_z) or None if no previous landmarks
        """
        if self.previous_landmarks is None or self.current_landmarks is None:
            return None

        prev = self.previous_landmarks.landmark[landmark_id]
        curr = self.current_landmarks.landmark[landmark_id]

        delta_x = curr.x - prev.x
        delta_y = curr.y - prev.y
        delta_z = curr.z - prev.z

        return (delta_x, delta_y, delta_z)

    def get_current_frame(self) -> Optional[np.ndarray]:
        """
        Get the current frame with pose overlay for dashboard visualization.

        If no frame has been processed yet, reads a fresh frame from the camera.

        Returns:
            BGR frame with pose landmarks drawn, or None if camera is unavailable
        """
        if self.current_frame is None:
            # No frame processed yet — grab one directly for the web feed
            rgb_frame = self._capture_rgb()
            if rgb_frame is None:
                return None
            pose_landmarks, _ = self._run_models(rgb_frame)
            frame_to_use = cv2.cvtColor(rgb_frame, cv2.COLOR_RGB2BGR)
            landmarks_to_use = pose_landmarks
        else:
            frame_to_use = self.current_frame.copy()
            landmarks_to_use = self.current_landmarks

        annotated_frame = frame_to_use.copy()

        if landmarks_to_use:
            self.mp_drawing.draw_landmarks(
                annotated_frame,
                landmarks_to_use,
                self.mp_pose.POSE_CONNECTIONS,
                landmark_drawing_spec=self.mp_drawing.DrawingSpec(
                    color=(0, 255, 0), thickness=2, circle_radius=2
                ),
                connection_drawing_spec=self.mp_drawing.DrawingSpec(
                    color=(0, 255, 255), thickness=2
                )
            )

        # FPS counter
        current_time = time.time()
        fps = 1.0 / (current_time - self.last_frame_time) if self.last_frame_time else 0
        self.last_frame_time = current_time

        cv2.putText(
            annotated_frame,
            f"FPS: {fps:.1f}",
            (10, 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            1,
            (0, 255, 0),
            2
        )

        return annotated_frame

    def update_thresholds(self, delta: float, raise_min: float,
                          shrug_min: Optional[float] = None,
                          mouth_open_min: Optional[float] = None):
        """
        Update detection thresholds in real-time.

        Args:
            delta: New delta_threshold value (speed of movement)
            raise_min: New raise_minimum value (range of movement)
            shrug_min: Shoulder height asymmetry threshold for shrug gestures
            mouth_open_min: Normalized nose-to-mouth threshold for mouth open
        """
        self.thresholds['delta_threshold'] = delta
        self.thresholds['raise_minimum'] = raise_min
        if shrug_min is not None:
            self.thresholds['shrug_minimum'] = shrug_min
        if mouth_open_min is not None:
            self.thresholds['mouth_open_minimum'] = mouth_open_min

    def get_thresholds(self) -> dict:
        """
        Get current detection thresholds.

        Returns:
            Dictionary of threshold values
        """
        return self.thresholds.copy()

    def is_active(self) -> bool:
        """
        Check if camera is active and capturing frames.

        Returns:
            True if camera is open and ready
        """
        return getattr(self, '_camera_started', False)

    def get_fps(self) -> float:
        """
        Get current FPS estimate.

        Returns:
            Frames per second
        """
        current_time = time.time()
        elapsed = current_time - self.last_frame_time
        return 1.0 / elapsed if elapsed > 0 else 0.0

    def detect_gestures(self, mappings: dict) -> List[Tuple[str, str]]:
        """
        Process one frame and detect configured gestures.

        Args:
            mappings: Dictionary mapping gesture names to button names

        Returns:
            List of (button_name, action) tuples where action is 'press' or 'release'
        """
        detected_events = []

        # Only pay for the face model when a mapped gesture uses it
        self.need_face = "mouth_open" in mappings

        # Process current frame
        landmarks = self.process_frame()
        self.rom = {}
        if landmarks is None:
            # Tracking lost: report every mapped gesture as absent, so held buttons
            # are released by the debounce (was: return [] -> button stuck pressed).
            self._gesture_on.clear()
            detected_events = [(button, 'release') for button in mappings.values()]
            # No pose detected - this is normal if person not in frame
            # Log occasionally to help debugging
            if not hasattr(self, '_pose_detection_counter'):
                self._pose_detection_counter = 0
            self._pose_detection_counter += 1
            if self._pose_detection_counter % 150 == 0:  # Log every 150 frames (~1 minute at 2.5 FPS)
                import logging
                logger = logging.getLogger(__name__)
                logger.debug("No pose detected in frame - make sure you're visible to the camera")
            return detected_events

        # Reset counter when pose is detected
        if hasattr(self, '_pose_detection_counter'):
            if self._pose_detection_counter > 0:
                import logging
                logger = logging.getLogger(__name__)
                logger.debug(f"Pose detected! (after {self._pose_detection_counter} frames without detection)")
            self._pose_detection_counter = 0

        # MediaPipe landmark indices
        LEFT_ELBOW = self.mp_pose.PoseLandmark.LEFT_ELBOW.value
        RIGHT_ELBOW = self.mp_pose.PoseLandmark.RIGHT_ELBOW.value
        LEFT_WRIST = self.mp_pose.PoseLandmark.LEFT_WRIST.value
        RIGHT_WRIST = self.mp_pose.PoseLandmark.RIGHT_WRIST.value
        LEFT_SHOULDER = self.mp_pose.PoseLandmark.LEFT_SHOULDER.value
        RIGHT_SHOULDER = self.mp_pose.PoseLandmark.RIGHT_SHOULDER.value

        # Check each configured gesture
        for gesture_name, button_name in mappings.items():
            gesture_detected = False

            if gesture_name == "left_elbow_raise":
                gesture_detected = self._check_elbow_raise(LEFT_ELBOW, LEFT_SHOULDER, gesture_name)

            elif gesture_name == "right_elbow_raise":
                gesture_detected = self._check_elbow_raise(RIGHT_ELBOW, RIGHT_SHOULDER, gesture_name)

            elif gesture_name == "left_arm_forward":
                gesture_detected = self._check_arm_forward(LEFT_WRIST)

            elif gesture_name == "right_arm_forward":
                gesture_detected = self._check_arm_forward(RIGHT_WRIST)

            elif gesture_name == "left_shoulder_shrug":
                gesture_detected = self._check_shoulder_shrug('left')

            elif gesture_name == "right_shoulder_shrug":
                gesture_detected = self._check_shoulder_shrug('right')

            elif gesture_name == "mouth_open":
                gesture_detected = self._check_mouth_open()

            # Generate press/release events based on detection
            if gesture_detected:
                detected_events.append((button_name, 'press'))
            else:
                detected_events.append((button_name, 'release'))

        # Update previous landmarks for next frame
        self.previous_landmarks = self.current_landmarks

        # Range of motion of each mapped movement (saved with every repetition)
        for gesture_name in mappings:
            value = compute_rom(gesture_name, self.current_landmarks, self.current_face_landmarks)
            if value is not None:
                self.rom[gesture_name] = value

        return detected_events

    def _hysteresis(self, gesture: str, value: float, threshold: float) -> bool:
        """
        Threshold with hysteresis: ON above `threshold`, stays ON until the value
        drops below RELEASE_RATIO * threshold.
        """
        limit = threshold * RELEASE_RATIO if gesture in self._gesture_on else threshold
        on = value > limit
        if on:
            self._gesture_on.add(gesture)
        else:
            self._gesture_on.discard(gesture)
        return on

    def _check_elbow_raise(self, elbow_id: int, shoulder_id: int,
                           gesture: str = "elbow_raise") -> bool:
        """
        Check if elbow is raised above shoulder.

        Args:
            elbow_id: MediaPipe landmark ID for elbow
            shoulder_id: MediaPipe landmark ID for shoulder

        Returns:
            True if gesture detected
        """
        if self.current_landmarks is None:
            return False

        elbow = self.current_landmarks.landmark[elbow_id]
        shoulder = self.current_landmarks.landmark[shoulder_id]

        # Check if elbow is raised (Y decreases upward in image coordinates)
        # Positive vertical_diff means elbow is above shoulder
        vertical_diff = shoulder.y - elbow.y

        # Check if elbow is currently raised (position check)
        is_raised = self._hysteresis(gesture, vertical_diff, self.thresholds['raise_minimum'])

        # If we have previous frame, also check for upward movement
        if self.previous_landmarks is not None:
            delta = self.calculate_landmark_delta(elbow_id)
            if delta:
                # delta[1] is negative when moving upward (Y decreases upward)
                # So we want delta_y to be negative (moving up) OR already raised
                delta_y = delta[1]  # Keep sign - negative means moving up

                # Check if moving upward (negative delta_y) with sufficient speed
                moving_up = delta_y < -self.thresholds['delta_threshold']

                # Gesture detected if:
                # 1. Elbow is currently raised above threshold, OR
                # 2. Elbow is moving upward with sufficient speed
                detected = is_raised or (moving_up and vertical_diff > 0)

                # Log diagnostic info occasionally (every 50 frames to help debugging)
                if hasattr(self, '_debug_counter'):
                    self._debug_counter += 1
                else:
                    self._debug_counter = 0

                if self._debug_counter % 50 == 0:
                    import logging
                    logger = logging.getLogger(__name__)
                    logger.info(
                        f"Elbow raise: vertical_diff={vertical_diff:.3f} "
                        f"(min={self.thresholds['raise_minimum']:.3f}), "
                        f"delta_y={delta_y:.3f} (threshold={self.thresholds['delta_threshold']:.3f}), "
                        f"is_raised={is_raised}, moving_up={moving_up}, detected={detected}"
                    )

                return detected

        # If no previous frame, just check if currently raised
        # Log first check to help debugging
        if not hasattr(self, '_first_check_logged'):
            import logging
            logger = logging.getLogger(__name__)
            logger.info(
                f"Elbow raise (no previous frame): vertical_diff={vertical_diff:.3f} "
                f"(threshold={self.thresholds['raise_minimum']:.3f}), detected={is_raised}"
            )
            self._first_check_logged = True

        return is_raised

    def _check_arm_forward(self, wrist_id: int) -> bool:
        """
        Check if arm is extended forward toward camera.

        Args:
            wrist_id: MediaPipe landmark ID for wrist

        Returns:
            True if gesture detected
        """
        if self.current_landmarks is None or self.previous_landmarks is None:
            return False

        # Check Z-axis movement (toward camera is positive)
        delta = self.calculate_landmark_delta(wrist_id)
        if delta is None:
            return False

        delta_z = delta[2]

        # Check if moving forward with sufficient speed
        return delta_z > self.thresholds['delta_threshold']

    def _check_shoulder_shrug(self, shrug_side: str) -> bool:
        """
        Check if one shoulder is raised significantly relative to the other.

        Args:
            shrug_side: 'left' or 'right' — which shoulder is being shrugged

        Returns:
            True if gesture detected
        """
        if self.current_landmarks is None:
            return False

        LEFT_SHOULDER = self.mp_pose.PoseLandmark.LEFT_SHOULDER.value
        RIGHT_SHOULDER = self.mp_pose.PoseLandmark.RIGHT_SHOULDER.value

        left_sh = self.current_landmarks.landmark[LEFT_SHOULDER]
        right_sh = self.current_landmarks.landmark[RIGHT_SHOULDER]

        # Y increases downward; a raised shoulder has a lower Y value.
        # Left shrug: left shoulder above right → right.y - left.y > threshold
        # Right shrug: right shoulder above left → left.y - right.y > threshold
        if shrug_side == 'left':
            diff = right_sh.y - left_sh.y
        else:
            diff = left_sh.y - right_sh.y

        return self._hysteresis(f"{shrug_side}_shoulder_shrug", diff,
                                self.thresholds['shrug_minimum'])

    def _check_mouth_open(self) -> bool:
        """
        Detect when mouth is open using face mesh landmarks (Holistic or FaceMesh).

        Uses mouth_ratio(): the inner-lip gap divided by face height, so
        the threshold works the same near and far from the camera.

        Returns:
            True if gesture detected
        """
        ratio = self.mouth_ratio(self.current_face_landmarks)
        if ratio is None:
            self._gesture_on.discard("mouth_open")
            return False
        return self._hysteresis("mouth_open", ratio, self.thresholds['mouth_open_minimum'])

    @staticmethod
    def mouth_ratio(face_landmarks) -> Optional[float]:
        """
        Mouth opening as a fraction of face height.

        gap    = lower inner lip (14).y - upper inner lip (13).y
        height = chin (152).y - forehead (10).y
        Landmarks are normalized to the IMAGE height, so the raw gap shrinks
        when the patient stands farther back (2026-11-29: ~0.10 at ~1 m vs
        ~0.008 at play distance for the same open mouth). Dividing by face
        height removes the distance. Y grows downward.

        Returns:
            gap / height, or None if no face or a degenerate face box.
        """
        if face_landmarks is None:
            return None
        lm = face_landmarks.landmark
        height = lm[152].y - lm[10].y
        if height < 1e-3:
            return None
        return (lm[14].y - lm[13].y) / height

    def cleanup(self):
        """Release camera and MediaPipe resources."""
        if getattr(self, '_camera_started', False):
            try:
                self._picam.stop()
                self._picam.close()
            except Exception:
                pass
            self._camera_started = False
        for name in ("holistic", "pose", "face_mesh"):
            model = getattr(self, name, None)
            if model:
                try:
                    model.close()
                except Exception:
                    pass
                setattr(self, name, None)

    def __del__(self):
        """Ensure cleanup on deletion."""
        self.cleanup()
