# PlayAble therapist app

Static web app (HTML + JS, no build step) for therapists: sign up / sign in, my patients,
new patient (full name, username, first password, movements), patient page (edit, reset
password, movements, sharing, delete), sessions with a reps-per-session chart, one session.

Decisions: Ido, 2026-12-13 (see `docs/missions/therapist-ui/STATUS.md` on the `sync` branch).

## How it fits together

```
therapist-app/  ──►  Supabase (database + sign-in, rules in supabase/migrations/)  ◄──  clinic Pi
                                                                                    core/cloud_sync.py
```

- `config.js` – cloud address + publishable key (public on purpose; the database rules protect the data).
- Patient passwords are hashed **in the browser** (PBKDF2-SHA256, 200 000 rounds) in the same
  format the Pi checks offline (`core/storage.py`). The cloud never sees a plain password.
- The browser only allows that hashing on `https://` or `localhost`, so the app must be served from one of those.

## Run it locally

Any static server on localhost works, e.g. from this folder:

```bash
python3 -m http.server 8765 --bind 127.0.0.1   # then open http://localhost:8765
```

(2026-12-13: on Ido's Mac macOS held this server at a firewall prompt; it was tested by running the
server on the Pi and tunnelling: `ssh -L 8765:127.0.0.1:8765 drorb@playable-c0e1.local 'cd ~/playable-dev/therapist-app && python3 -m http.server 8765 --bind 127.0.0.1'`.)

## Put it online (not done yet)

Any static host with HTTPS: GitHub Pages, Cloudflare Pages, Netlify. Upload this folder as is.
After that, in Supabase → Authentication → URL Configuration, set the Site URL to the app's address.

## Before real use

- Turn **Confirm email** back on (Supabase → Authentication → Email) together with a real email
  sender (custom SMTP, e.g. Resend). The built-in sender only mails project team members.
- Sign-up is open to anyone with the link (Ido's decision for now).

## Tested 2026-12-13 (Chrome, against the real project and the real Pi)

Sign up · new patient (validation, username suggestion, credentials shown once) · patient on the Pi:
sign in, forced new password, button choice, sessions → visible in the app with reps per movement ·
movement added → reaches the Pi · password reset → Pi forces a new password · share with a second
therapist (edit yes; delete / re-share no; "Leave") · delete a session → gone from the Pi's
"My sessions" · delete the patient (typed-name confirmation) → deleted on the Pi.
Hash compatibility: same output as Python `hashlib.pbkdf2_hmac` for the same salt.
