-- NULL means there is no scheduled expiration. Existing dates stay intact.
ALTER TABLE {schema}.client_credentials ALTER COLUMN expires_at DROP NOT NULL;
