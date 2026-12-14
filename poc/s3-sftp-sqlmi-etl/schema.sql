-- Azure SQL MI (also runs on SQL Server / LocalDB). Run once; batches are split on GO.
IF SCHEMA_ID('etl') IS NULL EXEC('CREATE SCHEMA etl');
GO
IF SCHEMA_ID('stg') IS NULL EXEC('CREATE SCHEMA stg');
GO
-- One row per (customer, file path, file content). This replaces any "newest modification date" watermark.
IF OBJECT_ID('etl.file_ledger') IS NULL
CREATE TABLE etl.file_ledger (
    file_id     INT IDENTITY PRIMARY KEY,
    customer_id VARCHAR(64)   NOT NULL,
    source_path NVARCHAR(400) NOT NULL,
    sha256      CHAR(64)      NOT NULL,
    file_time   DATETIME2(3)  NOT NULL,                     -- source modification time, UTC
    status      VARCHAR(16)   NOT NULL DEFAULT 'loading',   -- loading -> promoted
    loaded_at   DATETIME2(3)  NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT UQ_file UNIQUE (customer_id, source_path, sha256)
);
IF OBJECT_ID('etl.rejects') IS NULL
CREATE TABLE etl.rejects (file_id INT NOT NULL, line_no INT NOT NULL,
                          reason VARCHAR(100) NOT NULL, raw NVARCHAR(MAX) NULL);
-- Raw text only. Typing happens in the procedure, where a failure can be recorded.
IF OBJECT_ID('stg.orders_raw') IS NULL
CREATE TABLE stg.orders_raw (file_id INT NOT NULL, line_no INT NOT NULL,
    order_id NVARCHAR(MAX) NULL, order_amount NVARCHAR(MAX) NULL,
    currency_code NVARCHAR(MAX) NULL, order_status NVARCHAR(MAX) NULL);
-- Deliberately a heap: a clustered index makes bulk load sort, which waits for a memory grant
-- and timed out on a small instance.
IF OBJECT_ID('dbo.orders_final') IS NULL
CREATE TABLE dbo.orders_final (
    customer_id VARCHAR(64) NOT NULL, order_id NVARCHAR(64) NOT NULL,
    order_amount DECIMAL(18,2) NULL, currency_code VARCHAR(10) NULL, order_status NVARCHAR(32) NULL,
    file_id INT NOT NULL, file_time DATETIME2(3) NOT NULL, updated_at_utc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_orders_final PRIMARY KEY (customer_id, order_id));
GO
CREATE OR ALTER PROCEDURE etl.usp_promote_orders @file_id INT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;                       -- any error rolls the whole file back
    BEGIN TRANSACTION;

    DECLARE @customer VARCHAR(64), @status VARCHAR(16), @file_time DATETIME2(3);
    SELECT @customer = customer_id, @status = status, @file_time = file_time
      FROM etl.file_ledger WITH (UPDLOCK) WHERE file_id = @file_id;
    IF @customer IS NULL THROW 50001, 'unknown file_id', 1;
    IF @status = 'promoted' BEGIN COMMIT; RETURN; END;

    DECLARE @lock NVARCHAR(100) = CONCAT('orders:', @customer), @rc INT;
    EXEC @rc = sp_getapplock @Resource = @lock, @LockMode = 'Exclusive';   -- one promote per customer
    IF @rc < 0 THROW 50002, 'could not lock customer', 1;

    -- Bounded types here: sorting NVARCHAR(MAX) columns asks for a far larger memory grant.
    -- Over-length values are cut in #typed but never loaded, because their row gets a reason.
    SELECT line_no,
           CAST(LTRIM(RTRIM(order_id)) AS NVARCHAR(64))              AS order_id,
           TRY_CAST(NULLIF(order_amount, '') AS DECIMAL(18,2))       AS amount,
           CAST(NULLIF(UPPER(LTRIM(RTRIM(currency_code))), '') AS NVARCHAR(10)) AS currency_code,
           CAST(NULLIF(order_status, '') AS NVARCHAR(32))            AS order_status,
           CAST(CASE
               WHEN ISNULL(LTRIM(RTRIM(order_id)), '') = ''        THEN 'blank order_id'
               WHEN LEN(LTRIM(RTRIM(order_id))) > 64               THEN 'order_id too long'
               WHEN NULLIF(order_amount, '') IS NOT NULL
                    AND TRY_CAST(order_amount AS DECIMAL(18,2)) IS NULL THEN 'bad order_amount'
               WHEN LEN(LTRIM(RTRIM(currency_code))) > 10          THEN 'currency_code too long'
               WHEN LEN(order_status) > 32                         THEN 'order_status too long'
           END AS VARCHAR(100)) AS reason
      INTO #typed
      FROM stg.orders_raw WHERE file_id = @file_id;

    INSERT etl.rejects (file_id, line_no, reason, raw)
    SELECT @file_id, t.line_no, t.reason,
           CONCAT_WS(N'|', r.order_id, r.order_amount, r.currency_code, r.order_status)
      FROM #typed t JOIN stg.orders_raw r ON r.file_id = @file_id AND r.line_no = t.line_no
     WHERE t.reason IS NOT NULL;

    -- Duplicate order_id inside one file: the later line wins.
    SELECT order_id, amount, currency_code, order_status
      INTO #src
      FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY line_no DESC) AS rn
              FROM #typed WHERE reason IS NULL) d
     WHERE rn = 1;

    -- An older file never overwrites a row written by a newer one, whatever order they are processed in.
    -- YOUR CALL: a blank value currently means "no change". If partners use blank to clear a value,
    -- or blank should be an error, change these three COALESCEs.
    UPDATE f SET order_amount  = COALESCE(s.amount, f.order_amount),
                 currency_code = COALESCE(s.currency_code, f.currency_code),
                 order_status  = COALESCE(s.order_status, f.order_status),
                 file_id = @file_id, file_time = @file_time, updated_at_utc = SYSUTCDATETIME()
      FROM dbo.orders_final f JOIN #src s ON f.customer_id = @customer AND f.order_id = s.order_id
     WHERE @file_time >= f.file_time;

    INSERT dbo.orders_final (customer_id, order_id, order_amount, currency_code, order_status, file_id, file_time)
    SELECT @customer, s.order_id, s.amount, s.currency_code, s.order_status, @file_id, @file_time
      FROM #src s
     WHERE NOT EXISTS (SELECT 1 FROM dbo.orders_final f
                        WHERE f.customer_id = @customer AND f.order_id = s.order_id);

    DELETE stg.orders_raw WHERE file_id = @file_id;
    UPDATE etl.file_ledger SET status = 'promoted' WHERE file_id = @file_id;
    COMMIT;
END;
GO
