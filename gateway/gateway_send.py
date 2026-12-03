import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import logging
import subprocess
import sys
from typing import BinaryIO

sys.dont_write_bytecode = True
from capture import CAMERA_FOLDERS, FRAME_HEADER, GATEWAY_DIR, MAX_JPEG_BYTES


RECEIVER_HOST = "100.88.167.34"
RECEIVER_PORT = 8765
SEND_TIMEOUT_SECONDS = 5
LOGGER = logging.getLogger(__name__)


def read_frame(pipe: BinaryIO) -> tuple[int, int, bytes] | None:
    header = pipe.read(FRAME_HEADER.size)
    if not header:
        return None
    if len(header) != FRAME_HEADER.size:
        raise ValueError("Header ảnh từ capture.py chưa đủ")
    camera_id, captured_at_us, jpeg_size = FRAME_HEADER.unpack(header)
    if not (1 <= camera_id <= len(CAMERA_FOLDERS) and 0 < jpeg_size <= MAX_JPEG_BYTES):
        raise ValueError("Mã camera hoặc độ dài JPEG từ capture.py không hợp lệ")
    jpeg = pipe.read(jpeg_size)
    if len(jpeg) != jpeg_size:
        raise ValueError("JPEG từ capture.py chưa đủ dữ liệu")
    return camera_id, captured_at_us, jpeg


def send_frame(host: str, port: int, camera_id: int, captured_at_us: int, jpeg: bytes) -> bool:
    path = f"/frames/cam{camera_id}"
    headers = {"Content-Type": "image/jpeg", "X-Captured-At-Us": str(captured_at_us)}
    try:
        with closing(HTTPConnection(host, port, timeout=SEND_TIMEOUT_SECONDS)) as connection:
            connection.request("POST", path, body=jpeg, headers=headers)
            with connection.getresponse() as response:
                if not 200 <= response.status < 300:
                    LOGGER.error("Cam %d: receiver trả HTTP %d %s.", camera_id, response.status, response.reason)
                    return False
    except (OSError, HTTPException) as error:
        LOGGER.error("Cam %d: lỗi gửi tới %s:%d%s (%s).", camera_id, host, port, path, error)
        return False

    LOGGER.info("Cam %d: receiver đã nhận %d byte (timestamp %d).", camera_id, len(jpeg), captured_at_us)
    return True


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gọi capture.py và gửi JPEG trong RAM qua HTTP.")
    parser.add_argument("--receiver", default=RECEIVER_HOST, help="IP hoặc tên máy VLA")
    parser.add_argument("--port", type=int, default=RECEIVER_PORT)
    parser.add_argument("--once", action="store_true", help="Chụp và gửi một lượt rồi thoát")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    command = [sys.executable, "-B", str(GATEWAY_DIR / "capture.py")]
    if args.once:
        command.append("--once")
    try:
        with subprocess.Popen(command, stdout=subprocess.PIPE) as capture_process:
            try:
                with ThreadPoolExecutor(max_workers=len(CAMERA_FOLDERS)) as executor:
                    pending = {}
                    while (frame := read_frame(capture_process.stdout)) is not None:
                        camera_id, captured_at_us, jpeg = frame
                        previous = pending.get(camera_id)
                        if previous is not None and not previous.done():
                            LOGGER.warning("Cam %d: bỏ lượt này vì lần gửi trước còn đang chạy.", camera_id)
                            continue
                        pending[camera_id] = executor.submit(
                            send_frame, args.receiver, args.port, camera_id, captured_at_us, jpeg
                        )
                    if capture_process.wait() != 0:
                        LOGGER.error("capture.py đã thoát với lỗi.")
                        return 1
                    if args.once:
                        return 0 if pending and all(task.result() for task in pending.values()) else 1
                    LOGGER.error("capture.py đã đóng pipe.")
                    return 1
            finally:
                if capture_process.poll() is None:
                    capture_process.terminate()
    except KeyboardInterrupt:
        LOGGER.info("Đã dừng gateway.")
        return 0
    except (OSError, ValueError) as error:
        LOGGER.error("Gateway gặp lỗi: %s.", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
