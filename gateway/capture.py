import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPException
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from struct import Struct
import sys
from tempfile import NamedTemporaryFile
import time


GATEWAY_DIR = Path(__file__).resolve().parent
CAMERA_FOLDERS = {
    "10.59.192.11": GATEWAY_DIR / "images1",
    "10.59.192.22": GATEWAY_DIR / "images2",
    "10.59.192.33": GATEWAY_DIR / "images3",
}
CAPTURE_PATH = "/capture"
INTERVAL_SECONDS = 10
TIMEOUT_SECONDS = 5
MAX_IMAGES = 10
MAX_JPEG_BYTES = 2 * 1024 * 1024
# Camera ID (1 byte), Unix microseconds (8 bytes), JPEG length (4 bytes).
FRAME_HEADER = Struct("!BQI")
IMAGE_ID_FORMAT = "%d-%m-%Y_%H-%M-%S-%f"
VIETNAM_TIME = timezone(timedelta(hours=7))
LOGGER = logging.getLogger(__name__)


class InvalidCapture(Exception):
    """The ESP32 responded but did not provide a complete JPEG."""


def fetch_jpeg(host: str) -> bytes:
    with closing(HTTPConnection(host, timeout=TIMEOUT_SECONDS)) as connection:
        connection.request("GET", CAPTURE_PATH)
        with connection.getresponse() as response:
            if response.status != 200:
                raise InvalidCapture(f"ESP32 trả HTTP {response.status} {response.reason}")
            content_type = response.headers.get_content_type()
            if content_type != "image/jpeg":
                raise InvalidCapture(f"ESP32 trả kiểu dữ liệu {content_type}, cần image/jpeg")
            jpeg = response.read(MAX_JPEG_BYTES + 1)

    if len(jpeg) > MAX_JPEG_BYTES:
        raise InvalidCapture("JPEG vượt giới hạn 2 MiB")
    if not (jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9")):
        raise InvalidCapture("JPEG thiếu dấu bắt đầu hoặc kết thúc ảnh")
    return jpeg


def save_jpeg(image_dir: Path, jpeg: bytes, received_at: datetime) -> Path:
    image_path = image_dir / (received_at.strftime(IMAGE_ID_FORMAT) + ".jpg")
    temporary_file = NamedTemporaryFile(dir=image_dir, suffix=".part", delete=False)
    temporary_path = Path(temporary_file.name)
    try:
        with temporary_file:
            temporary_file.write(jpeg)
        temporary_path.rename(image_path)
    finally:
        temporary_path.unlink(missing_ok=True)
    return image_path


def image_timestamp(image_path: Path) -> datetime:
    try:
        return datetime.strptime(image_path.stem, IMAGE_ID_FORMAT).replace(tzinfo=VIETNAM_TIME)
    except ValueError:
        return datetime.fromtimestamp(image_path.stat().st_mtime, VIETNAM_TIME)


def prune_old_images(image_dir: Path) -> None:
    images = sorted(
        (
            path for path in image_dir.iterdir()
            if path.suffix.lower() in {".jpg", ".jpeg"} and path.is_file()
        ),
        key=lambda path: (image_timestamp(path), path.name),
    )
    for path in images[:-MAX_IMAGES]:
        path.unlink(missing_ok=True)


def capture_frame(host: str) -> tuple[int, bytes] | None:
    try:
        jpeg = fetch_jpeg(host)
    except (OSError, HTTPException) as error:
        LOGGER.error(
            "Không kết nối hoặc nhận đủ dữ liệu từ http://%s%s (%s). "
            "Kiểm tra laptop và ESP32-CAM có cùng Wi-Fi DucHanh, và kiểm tra IP camera.",
            host,
            CAPTURE_PATH,
            error,
        )
    except InvalidCapture as error:
        LOGGER.error("Không lấy được ảnh từ http://%s%s (%s).", host, CAPTURE_PATH, error)
    else:
        return time.time_ns() // 1000, jpeg
    return None


def write_debug_image(host: str, image_dir: Path, captured_at_us: int, jpeg: bytes) -> None:
    try:
        image_dir.mkdir(parents=True, exist_ok=True)
        captured_at = datetime.fromtimestamp(captured_at_us / 1_000_000, VIETNAM_TIME)
        path = save_jpeg(image_dir, jpeg, captured_at)
    except OSError as error:
        LOGGER.error("Không lưu được ảnh từ %s vào %s (%s).", host, image_dir, error)
        return

    LOGGER.info("Đã lưu %s/%s từ %s (%d byte).", image_dir.name, path.name, host, len(jpeg))
    try:
        prune_old_images(image_dir)
    except OSError as error:
        LOGGER.error("Không xoá được ảnh cũ trong %s (%s).", image_dir, error)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Chụp ảnh ESP32-CAM và đưa JPEG vào pipe của gateway.")
    parser.add_argument("--host", choices=CAMERA_FOLDERS, help="Chỉ lấy ảnh từ camera có IP này")
    parser.add_argument("--dir", nargs="?", const=GATEWAY_DIR, type=Path, metavar="THƯ_MỤC",
                        help="Ghi ảnh debug vào images1–images3 trong thư mục này (mặc định: gateway)")
    parser.add_argument("--once", action="store_true", help="Chụp một lượt rồi thoát")
    args = parser.parse_args()
    if args.dir is None and sys.stdout.isatty():
        parser.error("Dùng gateway_send.py để đọc pipe, hoặc thêm --dir để lưu ảnh.")
    cameras = {
        index: host for index, host in enumerate(CAMERA_FOLDERS, 1)
        if args.host is None or host == args.host
    }

    handlers = [logging.StreamHandler()]
    if args.dir is not None:
        handlers.append(RotatingFileHandler(
            GATEWAY_DIR / "capture.log", maxBytes=512 * 1024, backupCount=2, encoding="utf-8"
        ))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
    )
    LOGGER.info("Lấy ảnh từ %s mỗi %d giây.", ", ".join(cameras.values()), INTERVAL_SECONDS)
    if args.dir is not None:
        for host in cameras.values():
            (args.dir / CAMERA_FOLDERS[host].name).mkdir(parents=True, exist_ok=True)

    try:
        with ThreadPoolExecutor(max_workers=len(cameras)) as executor:
            while True:
                started_at = time.monotonic()
                captures = {executor.submit(capture_frame, host): camera_id for camera_id, host in cameras.items()}
                for task in as_completed(captures):
                    frame = task.result()
                    if frame is None:
                        continue
                    camera_id = captures[task]
                    captured_at_us, jpeg = frame
                    if args.dir is None:
                        sys.stdout.buffer.write(FRAME_HEADER.pack(camera_id, captured_at_us, len(jpeg)))
                        sys.stdout.buffer.write(jpeg)
                        sys.stdout.buffer.flush()
                    else:
                        host = cameras[camera_id]
                        write_debug_image(host, args.dir / CAMERA_FOLDERS[host].name, captured_at_us, jpeg)
                if args.once:
                    return
                time.sleep(max(0, INTERVAL_SECONDS - (time.monotonic() - started_at)))
    except (KeyboardInterrupt, BrokenPipeError):
        LOGGER.info("Đã dừng chụp ảnh.")


if __name__ == "__main__":
    main()
