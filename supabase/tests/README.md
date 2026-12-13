# Cloud database tests (Supabase)

Run against the real project after every change to `supabase/migrations/`.
Both scripts sign up throw-away therapists (`rls-*@example.com`) with the public
(publishable) key, so "Confirm email" must be off while testing.

```bash
SSL_CERT_FILE=/etc/ssl/cert.pem python3 supabase/tests/rls_test.py      # therapists: who sees / edits / deletes what
SSL_CERT_FILE=/etc/ssl/cert.pem python3 supabase/tests/device_test.py   # the Pi's functions
```

`device_test.py` needs a registered test Pi: sign up `pi-test-<x>@devices.playable.local`,
register it (see the end of the migration), and put `{"email": ..., "password": ...}` in
`supabase/tests/test_device.json` (git-ignored).

Clean up afterwards in the SQL editor:
```sql
delete from auth.users
 where email like 'rls-%@example.com' or email like 'pi-test-%@devices.playable.local';
```

Last run 2026-12-13 (after the session-details migration): rls_test 37/37, device_test 29/29.
