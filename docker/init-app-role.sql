-- Executed only on first initialization of the dedicated test volume.
-- Use psql variable quoting; never interpolate secrets into SQL source.
\getenv app_password SHIFT_MANAGER_DB_PASSWORD
CREATE ROLE shift_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'app_password';
ALTER DATABASE shift_test OWNER TO shift_app;
REVOKE CONNECT ON DATABASE shift_test FROM PUBLIC;
