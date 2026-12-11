from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = 'core'

    def ready(self):
        from django.db.models.signals import post_migrate

        from .discovery import sync_discovered_models

        post_migrate.connect(
            lambda **kwargs: sync_discovered_models(),
            dispatch_uid="core.sync_discovered_models",
        )
