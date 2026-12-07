from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]
    operations = [migrations.RunSQL(
        """
        CREATE FUNCTION accounts_revoke_sessions() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF (NEW.role, NEW.status, NEW.permissions) IS DISTINCT FROM
               (OLD.role, OLD.status, OLD.permissions) THEN
                NEW.auth_version := OLD.auth_version + 1;
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER accounts_security_change BEFORE UPDATE ON accounts_user
        FOR EACH ROW EXECUTE FUNCTION accounts_revoke_sessions();
        """,
        """
        DROP TRIGGER accounts_security_change ON accounts_user;
        DROP FUNCTION accounts_revoke_sessions();
        """,
    )]
