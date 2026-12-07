from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("staff", "0001_initial"), ("accounts", "0003_user_user_known_permissions")]
    operations = [migrations.RunSQL(
        """
        CREATE FUNCTION staff_reject_protected_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Protected staff identity or audit history' USING ERRCODE = '23514';
        END;
        $$;
        CREATE TRIGGER staff_fixed_email BEFORE UPDATE OF email ON accounts_user
        FOR EACH ROW WHEN (OLD.role = 'STAFF' AND NEW.email IS DISTINCT FROM OLD.email)
        EXECUTE FUNCTION staff_reject_protected_change();
        CREATE TRIGGER staff_fixed_identity BEFORE UPDATE ON staff_staffrecord
        FOR EACH ROW WHEN ((NEW.code, NEW.user_id) IS DISTINCT FROM (OLD.code, OLD.user_id))
        EXECUTE FUNCTION staff_reject_protected_change();
        CREATE TRIGGER staff_append_only_audit BEFORE UPDATE OR DELETE ON staff_auditentry
        FOR EACH ROW EXECUTE FUNCTION staff_reject_protected_change();
        """,
        """
        DROP TRIGGER staff_append_only_audit ON staff_auditentry;
        DROP TRIGGER staff_fixed_identity ON staff_staffrecord;
        DROP TRIGGER staff_fixed_email ON accounts_user;
        DROP FUNCTION staff_reject_protected_change();
        """,
    )]
