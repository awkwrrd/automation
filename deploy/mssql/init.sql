-- Run by the mssql-init service (sqlcmd as sa) every time the stack starts; safe to repeat.
-- Creates the Dockyard database and two logins:
--   wms          - the WMS itself (owner of the database)
--   wms_support  - read-only, for support staff in SQL Server Management Studio
-- Passwords come from .env (MSSQL_WMS_PASSWORD, MSSQL_SUPPORT_PASSWORD) through sqlcmd variables.
SET NOCOUNT ON;

-- UTF-8 collation: names and addresses with accents are stored as typed. Case-insensitive, like SQL Server's default.
IF DB_ID('wms') IS NULL CREATE DATABASE wms COLLATE Latin1_General_100_CI_AS_SC_UTF8;
IF DB_ID('wms_test') IS NULL CREATE DATABASE wms_test COLLATE Latin1_General_100_CI_AS_SC_UTF8;
GO
-- Readers never wait for writers (the WMS reads while its background sender writes), as on PostgreSQL.
IF (SELECT is_read_committed_snapshot_on FROM sys.databases WHERE name = 'wms') = 0
    ALTER DATABASE wms SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE;
IF (SELECT is_read_committed_snapshot_on FROM sys.databases WHERE name = 'wms_test') = 0
    ALTER DATABASE wms_test SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE;
GO
IF SUSER_ID('wms') IS NULL
    CREATE LOGIN wms WITH PASSWORD = '$(WMS_PASSWORD)', DEFAULT_DATABASE = wms, CHECK_POLICY = OFF;
ELSE
    ALTER LOGIN wms WITH PASSWORD = '$(WMS_PASSWORD)';
IF SUSER_ID('wms_support') IS NULL
    CREATE LOGIN wms_support WITH PASSWORD = '$(SUPPORT_PASSWORD)', DEFAULT_DATABASE = wms, CHECK_POLICY = OFF;
ELSE
    ALTER LOGIN wms_support WITH PASSWORD = '$(SUPPORT_PASSWORD)';
GO
USE wms;
IF USER_ID('wms') IS NULL CREATE USER wms FOR LOGIN wms;
ALTER ROLE db_owner ADD MEMBER wms;
IF USER_ID('wms_support') IS NULL CREATE USER wms_support FOR LOGIN wms_support;
-- read every table and view (the WMS denies the tables with credentials at start-up), see view definitions
ALTER ROLE db_datareader ADD MEMBER wms_support;
GRANT VIEW DEFINITION TO wms_support;
GRANT SHOWPLAN TO wms_support;
GO
USE wms_test;
IF USER_ID('wms') IS NULL CREATE USER wms FOR LOGIN wms;
ALTER ROLE db_owner ADD MEMBER wms;
GO
PRINT 'Dockyard SQL Server setup done';
