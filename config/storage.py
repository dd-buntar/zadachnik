from django.core.files.storage import FileSystemStorage


class PrivateFileStorage(FileSystemStorage):
    def url(self, name):
        raise NotImplementedError("Закрытые файлы не имеют публичного URL.")
