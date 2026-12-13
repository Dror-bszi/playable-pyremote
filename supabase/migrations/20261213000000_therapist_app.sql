-- PlayAble therapist app: cloud schema (Supabase, Postgres 15+)
--
-- Who can do what (decided by Ido, 2026-12-13):
--   * Therapist  = a Supabase Auth user (open sign-up). Sees and edits own patients and
--                  patients shared with them. Only the owner can delete a patient, share it,
--                  or delete its sessions.
--   * Clinic Pi  = a Supabase Auth user listed in public.devices. Touches data ONLY through
--                  the device_* functions below (pull patients, upload sessions, patient
--                  password / button changes). It never sees therapist data.
--   * anon       = nothing.
--
-- Patient passwords are never stored in plain text. The therapist app hashes them in the
-- browser in the same format the Pi already uses (core/storage.py):
--     pbkdf2_sha256$<iterations>$<salt hex>$<digest hex>
-- so the Pi can check a password offline. The hash lives in patient_secrets, which no
-- client role can read; patients are created with create_patient().
--
-- Run once in the Supabase SQL editor (or "supabase db push").

-- ------------------------------------------------------------------ tables

create table public.therapists (
    id            uuid primary key references auth.users (id) on delete cascade,
    email         text not null,
    display_name  text not null default '',
    created_at    timestamptz not null default now()
);

create table public.devices (
    id            uuid primary key default gen_random_uuid(),
    user_id       uuid not null unique references auth.users (id) on delete cascade,
    name          text not null,
    created_at    timestamptz not null default now(),
    last_seen_at  timestamptz
);

create table public.patients (
    id                    uuid primary key default gen_random_uuid(),
    owner_id              uuid not null default auth.uid()
                          references public.therapists (id) on delete cascade,
    full_name             text not null check (length(btrim(full_name)) between 1 and 100),
    username              text not null unique check (username ~ '^[a-z0-9._-]{3,32}$'),
    must_change_password  boolean not null default true,
    password_changed_at   timestamptz not null default now(),
    created_at            timestamptz not null default now(),
    updated_at            timestamptz not null default now()
);
create index patients_owner_idx on public.patients (owner_id);

-- Password hashes: no grants to any client role (functions only)
create table public.patient_secrets (
    patient_id     uuid primary key references public.patients (id) on delete cascade,
    password_hash  text not null check (password_hash like 'pbkdf2\_sha256$%')
);

create table public.patient_shares (
    patient_id    uuid not null references public.patients (id) on delete cascade,
    therapist_id  uuid not null references public.therapists (id) on delete cascade,
    created_at    timestamptz not null default now(),
    primary key (patient_id, therapist_id)
);
create index patient_shares_therapist_idx on public.patient_shares (therapist_id);

-- Movement names = core/gestures.py; button names = pyremoteplay/pipe_reader.py
create domain public.movement_name as text check (value in (
    'left_elbow_raise', 'right_elbow_raise', 'left_arm_forward', 'right_arm_forward',
    'left_shoulder_shrug', 'right_shoulder_shrug', 'mouth_open'));
create domain public.button_name as text check (value in (
    'UP', 'DOWN', 'LEFT', 'RIGHT', 'CROSS', 'CIRCLE', 'SQUARE', 'TRIANGLE',
    'L1', 'R1', 'L2', 'R2', 'L3', 'R3', 'OPTIONS', 'SHARE', 'TOUCHPAD'));

-- Movements the therapist chose for the patient
create table public.patient_movements (
    patient_id  uuid not null references public.patients (id) on delete cascade,
    movement    public.movement_name not null,
    created_at  timestamptz not null default now(),
    primary key (patient_id, movement)
);

-- Button the patient chose for each movement (set on the Pi, last change wins)
create table public.patient_buttons (
    patient_id  uuid not null references public.patients (id) on delete cascade,
    movement    public.movement_name not null,
    button      public.button_name not null,
    updated_at  timestamptz not null,
    primary key (patient_id, movement)
);

-- Sessions are created on the Pi (id from the Pi) and uploaded when they end
create table public.sessions (
    id               uuid primary key,
    patient_id       uuid not null references public.patients (id) on delete cascade,
    device_id        uuid references public.devices (id) on delete set null,
    started_at       timestamptz not null,
    ended_at         timestamptz,
    active_seconds   numeric not null default 0 check (active_seconds >= 0),
    planned_minutes  numeric,
    end_reason       text,
    uploaded_at      timestamptz not null default now()
);
create index sessions_patient_idx on public.sessions (patient_id, started_at desc);

create table public.session_counts (
    session_id  uuid not null references public.sessions (id) on delete cascade,
    movement    public.movement_name not null,
    button      public.button_name,
    reps        integer not null default 0 check (reps >= 0),
    primary key (session_id, movement)
);

-- ------------------------------------------------------------------ helpers

create function public.touch_updated_at() returns trigger
language plpgsql set search_path = '' as $$
begin
    new.updated_at := now();
    return new;
end $$;

create trigger patients_touch before update on public.patients
    for each row execute function public.touch_updated_at();

-- The owner can never be changed (a shared therapist edits, but can't take the patient)
create function public.keep_owner() returns trigger
language plpgsql set search_path = '' as $$
begin
    if new.owner_id is distinct from old.owner_id then
        raise exception 'owner_id cannot be changed';
    end if;
    return new;
end $$;

create trigger patients_keep_owner before update on public.patients
    for each row execute function public.keep_owner();

-- Every new Auth user becomes a therapist, except Pi device accounts
-- (created by hand in the dashboard with an @devices.playable.local email).
create function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    if new.email is null or new.email like '%@devices.playable.local' then
        return new;
    end if;
    insert into public.therapists (id, email, display_name)
    values (new.id, lower(new.email),
            coalesce(new.raw_user_meta_data ->> 'display_name', split_part(new.email, '@', 1)));
    return new;
end $$;

create trigger on_auth_user_created after insert on auth.users
    for each row execute function public.handle_new_user();

-- security definer so policies can use them without recursing into each other
create function public.is_owner(p_patient uuid) returns boolean
language sql stable security definer set search_path = '' as $$
    select exists (select 1 from public.patients
                   where id = p_patient and owner_id = auth.uid());
$$;

create function public.can_access_patient(p_patient uuid) returns boolean
language sql stable security definer set search_path = '' as $$
    select exists (select 1 from public.patients
                   where id = p_patient and owner_id = auth.uid())
        or exists (select 1 from public.patient_shares
                   where patient_id = p_patient and therapist_id = auth.uid());
$$;

create function public.current_device() returns uuid
language sql stable security definer set search_path = '' as $$
    select id from public.devices where user_id = auth.uid();
$$;

-- ------------------------------------------------------------------ privileges + RLS

revoke all on all tables in schema public from anon, authenticated;

alter table public.therapists      enable row level security;
alter table public.devices         enable row level security;
alter table public.patients        enable row level security;
alter table public.patient_secrets enable row level security;
alter table public.patient_shares  enable row level security;
alter table public.patient_movements enable row level security;
alter table public.patient_buttons enable row level security;
alter table public.sessions        enable row level security;
alter table public.session_counts  enable row level security;

-- therapists: own row only (other therapists are reached through the share functions)
grant select, update (display_name) on public.therapists to authenticated;
create policy therapists_self_read on public.therapists for select to authenticated
    using (id = auth.uid());
create policy therapists_self_update on public.therapists for update to authenticated
    using (id = auth.uid()) with check (id = auth.uid());

-- devices: no direct access (device_* functions only)

-- patients: created with create_patient(); passwords change via functions only
grant select on public.patients to authenticated;
grant update (full_name, username) on public.patients to authenticated;
grant delete on public.patients to authenticated;
-- owner_id is checked on the row itself: can_access_patient() can't see a row inserted
-- in the same statement, which broke INSERT ... RETURNING (found by the RLS test)
create policy patients_read on public.patients for select to authenticated
    using (owner_id = auth.uid() or public.can_access_patient(id));
create policy patients_edit on public.patients for update to authenticated
    using (public.can_access_patient(id)) with check (public.can_access_patient(id));
create policy patients_delete on public.patients for delete to authenticated
    using (owner_id = auth.uid());

-- shares: owner and the shared therapist see them; owner removes, a shared therapist can leave
grant select, delete on public.patient_shares to authenticated;
create policy shares_read on public.patient_shares for select to authenticated
    using (public.is_owner(patient_id) or therapist_id = auth.uid());
create policy shares_remove on public.patient_shares for delete to authenticated
    using (public.is_owner(patient_id) or therapist_id = auth.uid());

-- movements: anyone with access edits them
grant select, insert, delete on public.patient_movements to authenticated;
create policy movements_read on public.patient_movements for select to authenticated
    using (public.can_access_patient(patient_id));
create policy movements_add on public.patient_movements for insert to authenticated
    with check (public.can_access_patient(patient_id));
create policy movements_remove on public.patient_movements for delete to authenticated
    using (public.can_access_patient(patient_id));

-- buttons: read only for therapists (the patient picks them on the Pi)
grant select on public.patient_buttons to authenticated;
create policy buttons_read on public.patient_buttons for select to authenticated
    using (public.can_access_patient(patient_id));

-- sessions: read with access, delete by the owner only
grant select, delete on public.sessions to authenticated;
create policy sessions_read on public.sessions for select to authenticated
    using (public.can_access_patient(patient_id));
create policy sessions_delete on public.sessions for delete to authenticated
    using (public.is_owner(patient_id));

grant select on public.session_counts to authenticated;
create policy counts_read on public.session_counts for select to authenticated
    using (exists (select 1 from public.sessions s
                   where s.id = session_id and public.can_access_patient(s.patient_id)));

-- ------------------------------------------------------------------ therapist functions

-- New patient with first password and movements, in one step
create function public.create_patient(p_full_name text, p_username text, p_hash text,
                                      p_movements text[] default '{}') returns uuid
language plpgsql security definer set search_path = '' as $$
declare
    v_id uuid;
begin
    if not exists (select 1 from public.therapists where id = auth.uid()) then
        raise exception 'only therapists can add patients' using errcode = '42501';
    end if;
    insert into public.patients (owner_id, full_name, username)
    values (auth.uid(), btrim(p_full_name), lower(btrim(p_username)))
    returning id into v_id;
    insert into public.patient_secrets (patient_id, password_hash) values (v_id, p_hash);
    insert into public.patient_movements (patient_id, movement)
    select v_id, m from unnest(coalesce(p_movements, '{}')) as m
    on conflict do nothing;
    return v_id;
end $$;

-- Set or reset a patient's password (hash made in the browser). The patient must
-- choose a new one at the next sign-in on the Pi.
create function public.set_patient_password(p_patient uuid, p_hash text) returns void
language plpgsql security definer set search_path = '' as $$
begin
    if not public.can_access_patient(p_patient) then
        raise exception 'patient not found' using errcode = 'P0002';
    end if;
    update public.patient_secrets set password_hash = p_hash where patient_id = p_patient;
    update public.patients
       set must_change_password = true, password_changed_at = now()
     where id = p_patient;
end $$;

-- Share a patient with another therapist by email (owner only)
create function public.share_patient(p_patient uuid, p_email text) returns void
language plpgsql security definer set search_path = '' as $$
declare
    v_therapist uuid;
begin
    if not public.is_owner(p_patient) then
        raise exception 'only the patient''s therapist can share' using errcode = '42501';
    end if;
    select id into v_therapist from public.therapists where email = lower(btrim(p_email));
    if v_therapist is null then
        raise exception 'no therapist with that email' using errcode = 'P0002';
    end if;
    if v_therapist = auth.uid() then
        raise exception 'you already own this patient';
    end if;
    insert into public.patient_shares (patient_id, therapist_id)
    values (p_patient, v_therapist) on conflict do nothing;
end $$;

-- Owner + everyone the patient is shared with (for the patient page)
create function public.patient_team(p_patient uuid)
returns table (therapist_id uuid, email text, display_name text, is_owner boolean)
language sql stable security definer set search_path = '' as $$
    select t.id, t.email, t.display_name, t.id = p.owner_id
      from public.patients p
      join public.therapists t
        on t.id = p.owner_id
        or t.id in (select s.therapist_id from public.patient_shares s where s.patient_id = p.id)
     where p.id = p_patient and public.can_access_patient(p_patient)
     order by 4 desc, 2;
$$;

-- ------------------------------------------------------------------ device (Pi) functions

create function public.require_device() returns uuid
language plpgsql stable security definer set search_path = '' as $$
declare
    v_device uuid := public.current_device();
begin
    if v_device is null then
        raise exception 'not a registered device' using errcode = '42501';
    end if;
    return v_device;
end $$;

-- Everything the Pi needs to sign patients in offline. Patients missing from the
-- answer were deleted: the Pi removes them locally.
create function public.device_pull() returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
    v_device uuid := public.require_device();
    v_result jsonb;
begin
    update public.devices set last_seen_at = now() where id = v_device;
    select jsonb_build_object(
        'server_time', now(),
        'patients', coalesce(jsonb_agg(jsonb_build_object(
            'id', p.id,
            'full_name', p.full_name,
            'username', p.username,
            'password_hash', (select s.password_hash from public.patient_secrets s
                               where s.patient_id = p.id),
            'must_change_password', p.must_change_password,
            'password_changed_at', p.password_changed_at,
            'movements', coalesce((select jsonb_agg(m.movement order by m.movement)
                                     from public.patient_movements m
                                    where m.patient_id = p.id), '[]'::jsonb),
            'buttons', coalesce((select jsonb_object_agg(b.movement, jsonb_build_object(
                                            'button', b.button, 'updated_at', b.updated_at))
                                   from public.patient_buttons b
                                  where b.patient_id = p.id), '{}'::jsonb)
        ) order by p.username), '[]'::jsonb))
      into v_result
      from public.patients p;
    return v_result;
end $$;

-- The patient chose a new password on the Pi. Last change wins.
create function public.device_set_password(p_patient uuid, p_hash text, p_changed_at timestamptz)
returns boolean
language plpgsql security definer set search_path = '' as $$
declare
    v_rows integer;
begin
    perform public.require_device();
    update public.patients
       set must_change_password = false, password_changed_at = least(p_changed_at, now())
     where id = p_patient and password_changed_at < least(p_changed_at, now());
    get diagnostics v_rows = row_count;
    if v_rows > 0 then
        update public.patient_secrets set password_hash = p_hash where patient_id = p_patient;
    end if;
    return v_rows > 0;   -- false: a newer change (e.g. a therapist reset) wins
end $$;

-- The patient picked a button for a movement on the Pi. Last change wins.
create function public.device_set_button(p_patient uuid, p_movement text, p_button text,
                                         p_changed_at timestamptz) returns boolean
language plpgsql security definer set search_path = '' as $$
declare
    v_rows integer;
begin
    perform public.require_device();
    insert into public.patient_buttons (patient_id, movement, button, updated_at)
    values (p_patient, p_movement, p_button, least(p_changed_at, now()))
    on conflict (patient_id, movement) do update
        set button = excluded.button, updated_at = excluded.updated_at
        where public.patient_buttons.updated_at < excluded.updated_at;
    get diagnostics v_rows = row_count;
    return v_rows > 0;
end $$;

-- Upload one finished session. Safe to retry (same id = no change).
-- p_session: {"id", "patient_id", "started_at", "ended_at", "active_seconds",
--             "planned_minutes", "end_reason", "counts": [{"movement","button","reps"}]}
-- Returns 'ok', 'duplicate' or 'patient_gone' (patient deleted meanwhile: Pi drops it).
create function public.device_upload_session(p_session jsonb) returns text
language plpgsql security definer set search_path = '' as $$
declare
    v_device uuid := public.require_device();
    v_id uuid := (p_session ->> 'id')::uuid;
    v_patient uuid := (p_session ->> 'patient_id')::uuid;
begin
    if not exists (select 1 from public.patients where id = v_patient) then
        return 'patient_gone';
    end if;
    if exists (select 1 from public.sessions where id = v_id) then
        return 'duplicate';
    end if;
    insert into public.sessions (id, patient_id, device_id, started_at, ended_at,
                                 active_seconds, planned_minutes, end_reason)
    values (v_id, v_patient, v_device,
            (p_session ->> 'started_at')::timestamptz,
            (p_session ->> 'ended_at')::timestamptz,
            coalesce((p_session ->> 'active_seconds')::numeric, 0),
            (p_session ->> 'planned_minutes')::numeric,
            p_session ->> 'end_reason');
    insert into public.session_counts (session_id, movement, button, reps)
    select v_id, c ->> 'movement', c ->> 'button', coalesce((c ->> 'reps')::integer, 0)
      from jsonb_array_elements(coalesce(p_session -> 'counts', '[]'::jsonb)) c;
    return 'ok';
end $$;

-- A patient's own sessions, for "My sessions" on the Pi (reps and time only)
create function public.device_patient_sessions(p_patient uuid) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
begin
    perform public.require_device();
    return coalesce((
        select jsonb_agg(jsonb_build_object(
                   'id', s.id, 'started_at', s.started_at, 'ended_at', s.ended_at,
                   'active_seconds', s.active_seconds,
                   'counts', coalesce((select jsonb_object_agg(c.movement, c.reps)
                                         from public.session_counts c
                                        where c.session_id = s.id), '{}'::jsonb))
                   order by s.started_at desc)
          from public.sessions s where s.patient_id = p_patient), '[]'::jsonb);
end $$;

-- ------------------------------------------------------------------ function privileges

revoke execute on all functions in schema public from public, anon;
grant execute on function
    public.create_patient(text, text, text, text[]),
    public.set_patient_password(uuid, text),
    public.share_patient(uuid, text),
    public.patient_team(uuid),
    public.device_pull(),
    public.device_set_password(uuid, text, timestamptz),
    public.device_set_button(uuid, text, text, timestamptz),
    public.device_upload_session(jsonb),
    public.device_patient_sessions(uuid)
to authenticated;
-- Helpers used inside policies must stay executable for authenticated
grant execute on function public.is_owner(uuid), public.can_access_patient(uuid),
    public.current_device(), public.require_device() to authenticated;

-- ------------------------------------------------------------------ registering a Pi
-- 1. Dashboard > Authentication > Users > Add user:
--      email  pi-<hostname>@devices.playable.local, a long random password, auto-confirm
-- 2. SQL editor:
--      insert into public.devices (user_id, name)
--      select id, 'playable-c0e1' from auth.users
--       where email = 'pi-playable-c0e1@devices.playable.local';
-- 3. Put the email + password on the Pi's technician screen.
