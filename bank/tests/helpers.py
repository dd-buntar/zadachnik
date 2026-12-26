import tempfile
from unittest.mock import patch

from django.core.files.storage import FileSystemStorage


class TemporaryStorageMixin:
    def setUp(self):
        super().setUp()
        self._temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp_dir.cleanup)
        self.storage = FileSystemStorage(location=self._temp_dir.name)
        storage_patch = patch("bank.asset_files.default_storage", self.storage)
        storage_patch.start()
        self.addCleanup(storage_patch.stop)

    def stored_files(self):
        return list(self.storage.listdir("")[1]) + [
            path
            for root, _, files in self._walk()
            for path in files
        ]

    def all_files(self):
        result = []
        for root, _, files in self._walk():
            for name in files:
                result.append(f"{root}/{name}" if root else name)
        return sorted(result)

    def _walk(self):
        import os

        base = self.storage.location
        if not os.path.exists(base):
            return
        for root, dirs, files in os.walk(base):
            relative = os.path.relpath(root, base).replace("\\", "/")
            if relative == ".":
                relative = ""
            yield relative, dirs, files
