-- Runs once, as the postgres superuser, when the database is first created.
-- Least privilege: the web app and GeoServer each get their own non-superuser role.
-- Neither role is a superuser or has BYPASSRLS, so row-level security applies to both.

CREATE ROLE lulc_app LOGIN PASSWORD 'change-me-app' NOSUPERUSER NOBYPASSRLS CREATEDB;
CREATE ROLE geoserver_ro LOGIN PASSWORD 'change-me-geoserver' NOSUPERUSER NOBYPASSRLS;

CREATE DATABASE lulc OWNER lulc_app;

-- PostGIS must be created by a superuser. Installing it in template1 lets the
-- app role create Django's test database without superuser rights.
\connect template1
CREATE EXTENSION IF NOT EXISTS postgis;

\connect lulc
CREATE EXTENSION IF NOT EXISTS postgis;
GRANT CONNECT ON DATABASE lulc TO geoserver_ro;
GRANT USAGE ON SCHEMA public TO geoserver_ro;
-- Table-level SELECT grants for geoserver_ro are added by a Django migration,
-- after the tables exist, and only on the layers GeoServer publishes.
