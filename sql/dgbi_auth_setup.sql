-- ============================================================
-- dgbi_auth_setup.sql  (corrected)
-- University DGBI application accounts: 60 demo staff, 10 per department.
-- Demo password for every account: Demo@12345
--
-- WHY THIS DIFFERS FROM THE EARLIER VERSION
-- The previous script reused the same 10 email addresses for all six
-- departments. Because employment_email is UNIQUE and each INSERT used
-- ON CONFLICT ... DO UPDATE SET role_key = EXCLUDED.role_key, every
-- department block overwrote the one before it. The result was 10 accounts,
-- all ending up as 'University Management' -- so staff in the other five
-- offices could not sign in at all.
--
-- Each address is now prefixed with a department code (reg./bur./hr. etc),
-- which keeps all 60 rows distinct while leaving the names unchanged.
--
-- Run this after 03_create_roles_and_grants.sql, connected to university_dgbi,
-- with the auth role's password passed in: psql -v auth_pw="$DGBI_AUTH_ROLE_PASSWORD"
-- (setup_db.py does this from .env).
-- ============================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS dgbi_users (
    user_id BIGSERIAL PRIMARY KEY,
    employment_email VARCHAR(255) UNIQUE NOT NULL,
    full_name VARCHAR(150) NOT NULL,
    role_key VARCHAR(100) NOT NULL,
    department VARCHAR(150),
    password_hash TEXT NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- These values must match the ROLES dict keys in dashboard_app.py exactly.
    CONSTRAINT dgbi_users_role_check CHECK (
        role_key IN (
            'Registry',
            'Bursary',
            'HR',
            'Exams Office',
            'Research Office',
            'University Management'
        )
    )
);

-- Columns added after the first release; ADD IF NOT EXISTS upgrades an existing table.
--   session_epoch  bumped on logout, password change, deactivation and role change:
--                  every session token carries the epoch it was issued under, so
--                  bumping it ends all of that account's sessions, even across restarts.
ALTER TABLE dgbi_users ADD COLUMN IF NOT EXISTS session_epoch INT NOT NULL DEFAULT 0;
ALTER TABLE dgbi_users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ;
ALTER TABLE dgbi_users ADD COLUMN IF NOT EXISTS password_changed_at TIMESTAMPTZ;

-- Every sign-in attempt, for the lockout rule and the security report.
CREATE TABLE IF NOT EXISTS dgbi_login_attempt (
    attempt_id   BIGSERIAL PRIMARY KEY,
    email        VARCHAR(255) NOT NULL,
    attempted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    succeeded    BOOLEAN NOT NULL
);
CREATE INDEX IF NOT EXISTS dgbi_login_attempt_email_time ON dgbi_login_attempt (email, attempted_at);

-- Single multi-row INSERT: all 60 demo accounts, bcrypt-hashed passwords.
-- DO NOTHING on re-runs: a rebuild must not undo password changes,
-- deactivations or role changes made since in User Management.
INSERT INTO dgbi_users
    (employment_email, full_name, role_key, department, password_hash, is_active)
VALUES
    ('reg.amara.okafor1@masters.edu.ng', 'Amara Okafor', 'Registry', 'Registry', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('reg.daniel.obi2@masters.edu.ng', 'Daniel Obi', 'Registry', 'Registry', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('reg.chidinma.eze3@masters.edu.ng', 'Chidinma Eze', 'Registry', 'Registry', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('reg.emeka.nwosu4@masters.edu.ng', 'Emeka Nwosu', 'Registry', 'Registry', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('reg.zainab.bello5@masters.edu.ng', 'Zainab Bello', 'Registry', 'Registry', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('reg.tunde.adebayo6@masters.edu.ng', 'Tunde Adebayo', 'Registry', 'Registry', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('reg.adaeze.okoro7@masters.edu.ng', 'Adaeze Okoro', 'Registry', 'Registry', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('reg.michael.udo8@masters.edu.ng', 'Michael Udo', 'Registry', 'Registry', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('reg.ifeoma.ekanem9@masters.edu.ng', 'Ifeoma Ekanem', 'Registry', 'Registry', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('reg.samuel.adeyemi10@masters.edu.ng', 'Samuel Adeyemi', 'Registry', 'Registry', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('bur.amara.okafor1@masters.edu.ng', 'Amara Okafor', 'Bursary', 'Bursary', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('bur.daniel.obi2@masters.edu.ng', 'Daniel Obi', 'Bursary', 'Bursary', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('bur.chidinma.eze3@masters.edu.ng', 'Chidinma Eze', 'Bursary', 'Bursary', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('bur.emeka.nwosu4@masters.edu.ng', 'Emeka Nwosu', 'Bursary', 'Bursary', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('bur.zainab.bello5@masters.edu.ng', 'Zainab Bello', 'Bursary', 'Bursary', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('bur.tunde.adebayo6@masters.edu.ng', 'Tunde Adebayo', 'Bursary', 'Bursary', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('bur.adaeze.okoro7@masters.edu.ng', 'Adaeze Okoro', 'Bursary', 'Bursary', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('bur.michael.udo8@masters.edu.ng', 'Michael Udo', 'Bursary', 'Bursary', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('bur.ifeoma.ekanem9@masters.edu.ng', 'Ifeoma Ekanem', 'Bursary', 'Bursary', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('bur.samuel.adeyemi10@masters.edu.ng', 'Samuel Adeyemi', 'Bursary', 'Bursary', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('hr.amara.okafor1@masters.edu.ng', 'Amara Okafor', 'HR', 'Human Resources', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('hr.daniel.obi2@masters.edu.ng', 'Daniel Obi', 'HR', 'Human Resources', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('hr.chidinma.eze3@masters.edu.ng', 'Chidinma Eze', 'HR', 'Human Resources', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('hr.emeka.nwosu4@masters.edu.ng', 'Emeka Nwosu', 'HR', 'Human Resources', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('hr.zainab.bello5@masters.edu.ng', 'Zainab Bello', 'HR', 'Human Resources', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('hr.tunde.adebayo6@masters.edu.ng', 'Tunde Adebayo', 'HR', 'Human Resources', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('hr.adaeze.okoro7@masters.edu.ng', 'Adaeze Okoro', 'HR', 'Human Resources', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('hr.michael.udo8@masters.edu.ng', 'Michael Udo', 'HR', 'Human Resources', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('hr.ifeoma.ekanem9@masters.edu.ng', 'Ifeoma Ekanem', 'HR', 'Human Resources', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('hr.samuel.adeyemi10@masters.edu.ng', 'Samuel Adeyemi', 'HR', 'Human Resources', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('exm.amara.okafor1@masters.edu.ng', 'Amara Okafor', 'Exams Office', 'Examinations Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('exm.daniel.obi2@masters.edu.ng', 'Daniel Obi', 'Exams Office', 'Examinations Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('exm.chidinma.eze3@masters.edu.ng', 'Chidinma Eze', 'Exams Office', 'Examinations Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('exm.emeka.nwosu4@masters.edu.ng', 'Emeka Nwosu', 'Exams Office', 'Examinations Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('exm.zainab.bello5@masters.edu.ng', 'Zainab Bello', 'Exams Office', 'Examinations Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('exm.tunde.adebayo6@masters.edu.ng', 'Tunde Adebayo', 'Exams Office', 'Examinations Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('exm.adaeze.okoro7@masters.edu.ng', 'Adaeze Okoro', 'Exams Office', 'Examinations Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('exm.michael.udo8@masters.edu.ng', 'Michael Udo', 'Exams Office', 'Examinations Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('exm.ifeoma.ekanem9@masters.edu.ng', 'Ifeoma Ekanem', 'Exams Office', 'Examinations Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('exm.samuel.adeyemi10@masters.edu.ng', 'Samuel Adeyemi', 'Exams Office', 'Examinations Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('res.amara.okafor1@masters.edu.ng', 'Amara Okafor', 'Research Office', 'Research Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('res.daniel.obi2@masters.edu.ng', 'Daniel Obi', 'Research Office', 'Research Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('res.chidinma.eze3@masters.edu.ng', 'Chidinma Eze', 'Research Office', 'Research Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('res.emeka.nwosu4@masters.edu.ng', 'Emeka Nwosu', 'Research Office', 'Research Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('res.zainab.bello5@masters.edu.ng', 'Zainab Bello', 'Research Office', 'Research Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('res.tunde.adebayo6@masters.edu.ng', 'Tunde Adebayo', 'Research Office', 'Research Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('res.adaeze.okoro7@masters.edu.ng', 'Adaeze Okoro', 'Research Office', 'Research Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('res.michael.udo8@masters.edu.ng', 'Michael Udo', 'Research Office', 'Research Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('res.ifeoma.ekanem9@masters.edu.ng', 'Ifeoma Ekanem', 'Research Office', 'Research Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('res.samuel.adeyemi10@masters.edu.ng', 'Samuel Adeyemi', 'Research Office', 'Research Office', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('mgt.amara.okafor1@masters.edu.ng', 'Amara Okafor', 'University Management', 'University Management', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('mgt.daniel.obi2@masters.edu.ng', 'Daniel Obi', 'University Management', 'University Management', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('mgt.chidinma.eze3@masters.edu.ng', 'Chidinma Eze', 'University Management', 'University Management', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('mgt.emeka.nwosu4@masters.edu.ng', 'Emeka Nwosu', 'University Management', 'University Management', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('mgt.zainab.bello5@masters.edu.ng', 'Zainab Bello', 'University Management', 'University Management', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('mgt.tunde.adebayo6@masters.edu.ng', 'Tunde Adebayo', 'University Management', 'University Management', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('mgt.adaeze.okoro7@masters.edu.ng', 'Adaeze Okoro', 'University Management', 'University Management', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('mgt.michael.udo8@masters.edu.ng', 'Michael Udo', 'University Management', 'University Management', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('mgt.ifeoma.ekanem9@masters.edu.ng', 'Ifeoma Ekanem', 'University Management', 'University Management', crypt('Demo@12345', gen_salt('bf', 10)), TRUE),
    ('mgt.samuel.adeyemi10@masters.edu.ng', 'Samuel Adeyemi', 'University Management', 'University Management', crypt('Demo@12345', gen_salt('bf', 10)), TRUE)
ON CONFLICT (employment_email) DO NOTHING;

-- ------------------------------------------------------------
-- Accounts are only ever reached through the functions below.
-- No dashboard role may read dgbi_users or dgbi_login_attempt (03's
-- "SELECT ON ALL TABLES" would otherwise hand management_role every
-- password hash). The functions run with the owner's rights, never
-- return a hash, and are granted to exactly the role that needs each:
--   dgbi_auth_role   sign-in, session checks, sign-out, own password change
--   management_role  user administration (list, create, role, activate, reset)
-- ------------------------------------------------------------

REVOKE ALL ON dgbi_users, dgbi_login_attempt FROM PUBLIC, registry_role, bursary_role, hr_role,
                                                  exams_role, research_role, management_role;

SELECT 'CREATE ROLE dgbi_auth_role LOGIN'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dgbi_auth_role') \gexec
ALTER ROLE dgbi_auth_role LOGIN PASSWORD :'auth_pw';

-- Old signatures from earlier versions of this file.
DROP FUNCTION IF EXISTS dgbi_authenticate(TEXT, TEXT);
DROP FUNCTION IF EXISTS dgbi_active_user(BIGINT);

-- Password rule, enforced here so no caller can skip it.
CREATE OR REPLACE FUNCTION dgbi_password_ok(p_password TEXT) RETURNS BOOLEAN
LANGUAGE sql IMMUTABLE AS $$
    SELECT length(p_password) BETWEEN 10 AND 128
       AND p_password ~ '[A-Za-z]' AND p_password ~ '[0-9]'
$$;

-- Sign-in. status: 'ok' (account columns filled), 'invalid', or 'locked'
-- (retry_after seconds). 5 failures within 15 minutes since the last
-- success lock the email; the lockout survives restarts because the
-- attempts are stored. An unknown email still costs one bcrypt, so
-- response time doesn't reveal which emails have accounts.
CREATE OR REPLACE FUNCTION dgbi_authenticate(p_email TEXT, p_password TEXT)
RETURNS TABLE (status TEXT, retry_after INT, user_id BIGINT, employment_email VARCHAR,
               full_name VARCHAR, role_key VARCHAR, department VARCHAR, session_epoch INT)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_email  TEXT := left(lower(trim(p_email)), 255);
    v_user   dgbi_users%ROWTYPE;
    v_since  TIMESTAMPTZ;
    v_fails  INT;
    v_oldest TIMESTAMPTZ;
BEGIN
    SELECT GREATEST(now() - interval '15 minutes',
                    COALESCE(MAX(a.attempted_at) FILTER (WHERE a.succeeded), '-infinity'))
      INTO v_since FROM dgbi_login_attempt a WHERE a.email = v_email;
    SELECT COUNT(*), MIN(a.attempted_at) INTO v_fails, v_oldest
      FROM dgbi_login_attempt a
     WHERE a.email = v_email AND NOT a.succeeded AND a.attempted_at > v_since;
    IF v_fails >= 5 THEN
        RETURN QUERY SELECT 'locked'::TEXT,
            GREATEST(1, CEIL(EXTRACT(EPOCH FROM v_oldest + interval '15 minutes' - now())))::INT,
            NULL::BIGINT, NULL::VARCHAR, NULL::VARCHAR, NULL::VARCHAR, NULL::VARCHAR, NULL::INT;
        RETURN;
    END IF;

    SELECT * INTO v_user FROM dgbi_users u WHERE lower(u.employment_email) = v_email AND u.is_active;
    IF FOUND AND v_user.password_hash = crypt(p_password, v_user.password_hash) THEN
        INSERT INTO dgbi_login_attempt (email, succeeded) VALUES (v_email, TRUE);
        UPDATE dgbi_users u SET last_login_at = now() WHERE u.user_id = v_user.user_id;
        RETURN QUERY SELECT 'ok'::TEXT, 0, v_user.user_id, v_user.employment_email, v_user.full_name,
                            v_user.role_key, v_user.department, v_user.session_epoch;
    ELSE
        IF NOT FOUND THEN
            PERFORM crypt(p_password, gen_salt('bf', 10));
        END IF;
        INSERT INTO dgbi_login_attempt (email, succeeded) VALUES (v_email, FALSE);
        DELETE FROM dgbi_login_attempt a WHERE a.attempted_at < now() - interval '90 days';
        RETURN QUERY SELECT 'invalid'::TEXT, 0, NULL::BIGINT, NULL::VARCHAR, NULL::VARCHAR,
                            NULL::VARCHAR, NULL::VARCHAR, NULL::INT;
    END IF;
END $$;

-- Re-checks a remembered or running session: the account must still be
-- active and the token's epoch current (not signed out, password unchanged).
CREATE OR REPLACE FUNCTION dgbi_active_user(p_user_id BIGINT, p_epoch INT)
RETURNS TABLE (user_id BIGINT, employment_email VARCHAR, full_name VARCHAR,
               role_key VARCHAR, department VARCHAR, session_epoch INT)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT u.user_id, u.employment_email, u.full_name, u.role_key, u.department, u.session_epoch
    FROM dgbi_users u
    WHERE u.user_id = p_user_id AND u.is_active AND u.session_epoch = p_epoch
$$;

-- Sign out: ends every session of the account (only a holder of a current
-- session can do it, since the epoch must match).
CREATE OR REPLACE FUNCTION dgbi_end_sessions(p_user_id BIGINT, p_epoch INT)
RETURNS VOID LANGUAGE sql VOLATILE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    UPDATE dgbi_users SET session_epoch = session_epoch + 1
    WHERE user_id = p_user_id AND session_epoch = p_epoch
$$;

-- Change your own password. Returns the new session epoch (other sessions
-- are signed out), or NULL when the current password or session is wrong.
CREATE OR REPLACE FUNCTION dgbi_change_password(p_user_id BIGINT, p_epoch INT,
                                                p_current TEXT, p_new TEXT)
RETURNS INT LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE v_epoch INT;
BEGIN
    IF NOT dgbi_password_ok(p_new) THEN
        RAISE EXCEPTION 'password does not meet the policy' USING ERRCODE = '22023';
    END IF;
    UPDATE dgbi_users
       SET password_hash = crypt(p_new, gen_salt('bf', 10)), password_changed_at = now(),
           session_epoch = session_epoch + 1
     WHERE user_id = p_user_id AND is_active AND session_epoch = p_epoch
       AND password_hash = crypt(p_current, password_hash)
    RETURNING session_epoch INTO v_epoch;
    RETURN v_epoch;
END $$;

-- ---------- User administration (management_role) ----------

CREATE OR REPLACE FUNCTION dgbi_list_users()
RETURNS TABLE (user_id BIGINT, employment_email VARCHAR, full_name VARCHAR, role_key VARCHAR,
               department VARCHAR, is_active BOOLEAN, last_login_at TIMESTAMPTZ,
               password_changed_at TIMESTAMPTZ, created_at TIMESTAMPTZ,
               failed_logins_24h BIGINT)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT u.user_id, u.employment_email, u.full_name, u.role_key, u.department, u.is_active,
           u.last_login_at, u.password_changed_at, u.created_at,
           (SELECT COUNT(*) FROM dgbi_login_attempt a
             WHERE a.email = lower(u.employment_email) AND NOT a.succeeded
               AND a.attempted_at > now() - interval '24 hours')
    FROM dgbi_users u ORDER BY u.role_key, u.full_name
$$;

-- Failed sign-ins for emails that have no account (probing) are only visible here.
CREATE OR REPLACE FUNCTION dgbi_failed_logins(p_hours INT)
RETURNS TABLE (email VARCHAR, failures BIGINT, last_attempt TIMESTAMPTZ, has_account BOOLEAN)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT a.email, COUNT(*), MAX(a.attempted_at),
           EXISTS (SELECT 1 FROM dgbi_users u WHERE lower(u.employment_email) = a.email)
    FROM dgbi_login_attempt a
    WHERE NOT a.succeeded AND a.attempted_at > now() - make_interval(hours => LEAST(p_hours, 24 * 90))
    GROUP BY a.email ORDER BY COUNT(*) DESC, MAX(a.attempted_at) DESC
    LIMIT 500
$$;

CREATE OR REPLACE FUNCTION dgbi_create_user(p_email TEXT, p_full_name TEXT, p_role TEXT,
                                            p_department TEXT, p_password TEXT)
RETURNS BIGINT LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE v_id BIGINT;
BEGIN
    IF NOT dgbi_password_ok(p_password) THEN
        RAISE EXCEPTION 'password does not meet the policy' USING ERRCODE = '22023';
    END IF;
    IF lower(trim(p_email)) !~ '^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$' THEN
        RAISE EXCEPTION 'invalid email address' USING ERRCODE = '22023';
    END IF;
    INSERT INTO dgbi_users (employment_email, full_name, role_key, department, password_hash)
    VALUES (lower(trim(p_email)), trim(p_full_name), p_role, NULLIF(trim(p_department), ''),
            crypt(p_password, gen_salt('bf', 10)))
    RETURNING user_id INTO v_id;
    RETURN v_id;
END $$;

-- Role change and deactivation end the account's sessions, so they take
-- effect at once instead of when the session would have expired.
CREATE OR REPLACE FUNCTION dgbi_set_user_role(p_user_id BIGINT, p_role TEXT)
RETURNS VOID LANGUAGE sql VOLATILE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    UPDATE dgbi_users SET role_key = p_role, session_epoch = session_epoch + 1
    WHERE user_id = p_user_id AND role_key IS DISTINCT FROM p_role
$$;

CREATE OR REPLACE FUNCTION dgbi_set_user_active(p_user_id BIGINT, p_active BOOLEAN)
RETURNS VOID LANGUAGE sql VOLATILE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    UPDATE dgbi_users SET is_active = p_active, session_epoch = session_epoch + 1
    WHERE user_id = p_user_id AND is_active IS DISTINCT FROM p_active
$$;

CREATE OR REPLACE FUNCTION dgbi_reset_password(p_user_id BIGINT, p_password TEXT)
RETURNS VOID LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
    IF NOT dgbi_password_ok(p_password) THEN
        RAISE EXCEPTION 'password does not meet the policy' USING ERRCODE = '22023';
    END IF;
    UPDATE dgbi_users
       SET password_hash = crypt(p_password, gen_salt('bf', 10)), password_changed_at = now(),
           session_epoch = session_epoch + 1
     WHERE user_id = p_user_id;
    -- An admin reset also clears a lockout.
    INSERT INTO dgbi_login_attempt (email, succeeded)
    SELECT lower(employment_email), TRUE FROM dgbi_users WHERE user_id = p_user_id;
END $$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON FUNCTION dgbi_authenticate(TEXT, TEXT), dgbi_active_user(BIGINT, INT),
                          dgbi_end_sessions(BIGINT, INT),
                          dgbi_change_password(BIGINT, INT, TEXT, TEXT) TO dgbi_auth_role;
GRANT EXECUTE ON FUNCTION dgbi_list_users(), dgbi_failed_logins(INT),
                          dgbi_create_user(TEXT, TEXT, TEXT, TEXT, TEXT),
                          dgbi_set_user_role(BIGINT, TEXT), dgbi_set_user_active(BIGINT, BOOLEAN),
                          dgbi_reset_password(BIGINT, TEXT) TO management_role;

-- Verification: expect 60 rows, 10 per role.
SELECT role_key, COUNT(*) AS accounts
FROM dgbi_users
GROUP BY role_key
ORDER BY role_key;
