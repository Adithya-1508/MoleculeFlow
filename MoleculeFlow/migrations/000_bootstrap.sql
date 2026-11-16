CREATE SCHEMA moleculeflow_meta;

CREATE TABLE moleculeflow_meta.schema_migrations (
    version integer PRIMARY KEY CONSTRAINT version_nonnegative CHECK (version >= 0),
    checksum_sha256 text NOT NULL
        CONSTRAINT checksum_format CHECK (checksum_sha256 ~ '^[0123456789abcdef]{64}$'),
    applied_at timestamptz NOT NULL DEFAULT now()
);

GRANT USAGE ON SCHEMA moleculeflow_meta TO moleculeflow_readiness;
GRANT SELECT ON moleculeflow_meta.schema_migrations TO moleculeflow_readiness;
