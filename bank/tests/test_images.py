from io import BytesIO
from unittest import TestCase

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from bank.images import (
    MAX_IMAGE_BYTES,
    MAX_IMAGE_HEIGHT,
    MAX_IMAGE_PIXELS,
    MAX_IMAGE_WIDTH,
    validate_image,
)


def make_image(format_name="PNG", size=(20, 10), mode="RGB", **kwargs):
    buffer = BytesIO()
    color = 1 if mode == "1" else "white"
    image = Image.new(mode, size, color)
    image.save(buffer, format=format_name, **kwargs)
    return buffer.getvalue()


def uploaded(data, name="file.bin"):
    return SimpleUploadedFile(name, data, content_type="application/octet-stream")


def png_without_data():
    png = make_image()
    # Сигнатура и IHDR, затем сразу IEND с исходной контрольной суммой.
    return png[:33] + png[-12:]


def png_with_truncated_end():
    return make_image()[:-1]


class ImageValidationTests(TestCase):
    def test_png_without_idat(self):
        with self.assertRaises(ValidationError):
            validate_image(uploaded(png_without_data()))

    def test_png_with_truncated_iend(self):
        with self.assertRaises(ValidationError):
            validate_image(uploaded(png_with_truncated_end()))

    def test_valid_jpeg_and_png_are_detected_by_content(self):
        jpeg = validate_image(uploaded(make_image("JPEG"), "renamed.png"))
        self.assertEqual(jpeg.media_type, "image/jpeg")
        self.assertEqual(jpeg.extension, ".jpg")
        self.assertEqual(jpeg.image_format, "JPEG")
        self.assertEqual((jpeg.width, jpeg.height), (20, 10))

        png = validate_image(uploaded(make_image("PNG"), "renamed.jpg"))
        self.assertEqual(png.media_type, "image/png")
        self.assertEqual(png.extension, ".png")
        self.assertEqual(png.image_format, "PNG")

    def test_empty_corrupted_unsupported_and_animated_files_are_rejected(self):
        valid_jpeg = make_image("JPEG", size=(100, 100))
        frame = Image.new("RGBA", (10, 10), "red")
        second = Image.new("RGBA", (10, 10), "blue")
        animated = BytesIO()
        frame.save(animated, format="PNG", save_all=True, append_images=[second], duration=50)
        cases = {
            "empty": b"",
            "text": b"not an image",
            "gif": make_image("GIF"),
            "bmp": make_image("BMP"),
            "truncated_jpeg": valid_jpeg[: len(valid_jpeg) // 2],
            "animated_png": animated.getvalue(),
        }
        for name, data in cases.items():
            with self.subTest(name=name), self.assertRaises(ValidationError):
                validate_image(uploaded(data))

    def test_dimension_and_pixel_boundaries(self):
        accepted = validate_image(uploaded(make_image("PNG", (MAX_IMAGE_WIDTH, 1), "1")))
        self.assertEqual(accepted.width, MAX_IMAGE_WIDTH)

        for size in (
            (MAX_IMAGE_WIDTH + 1, 1),
            (1, MAX_IMAGE_HEIGHT + 1),
            (4001, 3000),
        ):
            with self.subTest(size=size), self.assertRaises(ValidationError):
                validate_image(uploaded(make_image("PNG", size, "1")))

        exact = validate_image(
            uploaded(make_image("PNG", (4000, 3000), "1"))
        )
        self.assertEqual(exact.width * exact.height, MAX_IMAGE_PIXELS)

    def test_file_size_boundary_is_inclusive(self):
        base = make_image("JPEG", size=(2, 2))
        exact = base + b"\x00" * (MAX_IMAGE_BYTES - len(base))
        self.assertEqual(len(exact), MAX_IMAGE_BYTES)
        self.assertEqual(validate_image(uploaded(exact)).media_type, "image/jpeg")
        too_large = exact + b"\x00"
        with self.assertRaises(ValidationError):
            validate_image(uploaded(too_large))

    def test_validator_resets_stream_position(self):
        stream = uploaded(make_image("PNG"))
        validate_image(stream)
        self.assertEqual(stream.tell(), 0)
