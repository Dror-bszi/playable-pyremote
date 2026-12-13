-- Session details for the therapist (Ido, 2026-12-13):
--   * range of motion per movement (median / max of the peak of every repetition),
--   * median hold time per movement, moving time (breaks over 30 s left out),
--   * the patient's answers after the session: effort (Borg CR10, 0-10) and pain (0-10).
-- The Pi computes the numbers (core/session_summary.py) and uploads them with the session.
-- The patient answers AFTER the upload, so uploading the same session again now updates it.

alter table public.sessions
    add column moving_seconds numeric check (moving_seconds >= 0),
    add column effort smallint check (effort between 0 and 10),
    add column pain smallint check (pain between 0 and 10);

alter table public.session_counts
    add column hold_median_s numeric,
    add column rom_median numeric,
    add column rom_max numeric,
    add column rom_unit text;

-- Same signature and grants as before. Returns 'ok' (new), 'updated' (already there:
-- times, answers and counts replaced) or 'patient_gone'.
create or replace function public.device_upload_session(p_session jsonb) returns text
language plpgsql security definer set search_path = '' as $$
declare
    v_device uuid := public.require_device();
    v_id uuid := (p_session ->> 'id')::uuid;
    v_patient uuid := (p_session ->> 'patient_id')::uuid;
    v_result text := 'ok';
begin
    if not exists (select 1 from public.patients where id = v_patient) then
        return 'patient_gone';
    end if;
    if exists (select 1 from public.sessions where id = v_id) then
        if not exists (select 1 from public.sessions where id = v_id and patient_id = v_patient) then
            raise exception 'session belongs to another patient';
        end if;
        update public.sessions set
            ended_at = (p_session ->> 'ended_at')::timestamptz,
            active_seconds = coalesce((p_session ->> 'active_seconds')::numeric, active_seconds),
            moving_seconds = (p_session ->> 'moving_seconds')::numeric,
            end_reason = p_session ->> 'end_reason',
            effort = (p_session ->> 'effort')::smallint,
            pain = (p_session ->> 'pain')::smallint
         where id = v_id;
        delete from public.session_counts where session_id = v_id;
        v_result := 'updated';
    else
        insert into public.sessions (id, patient_id, device_id, started_at, ended_at, active_seconds,
                                     planned_minutes, end_reason, moving_seconds, effort, pain)
        values (v_id, v_patient, v_device,
                (p_session ->> 'started_at')::timestamptz,
                (p_session ->> 'ended_at')::timestamptz,
                coalesce((p_session ->> 'active_seconds')::numeric, 0),
                (p_session ->> 'planned_minutes')::numeric,
                p_session ->> 'end_reason',
                (p_session ->> 'moving_seconds')::numeric,
                (p_session ->> 'effort')::smallint,
                (p_session ->> 'pain')::smallint);
    end if;
    insert into public.session_counts (session_id, movement, button, reps, hold_median_s,
                                       rom_median, rom_max, rom_unit)
    select v_id, c ->> 'movement', c ->> 'button', coalesce((c ->> 'reps')::integer, 0),
           (c ->> 'hold_median_s')::numeric, (c ->> 'rom_median')::numeric,
           (c ->> 'rom_max')::numeric, c ->> 'rom_unit'
      from jsonb_array_elements(coalesce(p_session -> 'counts', '[]'::jsonb)) c;
    return v_result;
end $$;
