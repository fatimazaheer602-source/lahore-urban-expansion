from django.apps import AppConfig
from django.db.models.signals import post_migrate


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"

    def ready(self):
        post_migrate.connect(ensure_role_groups, dispatch_uid="accounts.ensure_role_groups")


def ensure_role_groups(sender=None, **kwargs):
    """Create the four role groups with their permissions after every migrate (idempotent)."""
    if sender is None or sender.name != "portal":  # run once, after the last app migrates
        return
    from django.contrib.auth.models import Group, Permission

    from .roles import GROUP_NAMES, ROLE_PERMISSIONS

    for role, group_name in GROUP_NAMES.items():
        group, _ = Group.objects.get_or_create(name=group_name)
        perms = []
        for dotted in ROLE_PERMISSIONS[role]:
            app_label, codename = dotted.split(".")
            perm = Permission.objects.filter(content_type__app_label=app_label, codename=codename).first()
            if perm is not None:
                perms.append(perm)
        group.permissions.set(perms)
