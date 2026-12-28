# ESP32-CAM Web Server

This firmware builds on Espressif's [CameraWebServer example for Arduino](https://github.com/espressif/arduino-esp32/blob/master/libraries/ESP32/examples/Camera/CameraWebServer/CameraWebServer.ino) and adds automatic Wi-Fi reconnection and a static IP address for each camera.

With an AI Thinker ESP32-CAM, you can watch live video, capture JPEG snapshots, and adjust camera settings from a browser. An optional Python gateway collects snapshots from up to three cameras and forwards them to a server.

## Quick start

1. Open this project in VS Code with the PlatformIO extension installed.
2. In [src/main.cpp](src/main.cpp), set `ssid` and `password` for your 2.4 GHz Wi-Fi network. Choose a unique `CAMERA_ID` (1, 2, or 3) for each board. Use `1` for a single camera.
3. Set `CAMERA_IP` to an unused address on your network. Set `WIFI_GATEWAY` and `WIFI_SUBNET` to match your router and subnet mask.
4. Connect the board to your computer and select **PlatformIO → Upload**. Once the upload finishes, open **Serial Monitor** at **115200 baud** and reset the board.
5. On a device connected to the same network, open the URL printed after `[WEB] Camera ready at`.

## Camera URLs

These examples use the default IP address for camera 1. Replace it with your camera's address if needed.

| Action | URL |
| --- | --- |
| Open the camera controls | `http://10.59.192.11/` |
| Capture a JPEG snapshot | `http://10.59.192.11/capture` |
| Watch the live MJPEG stream | `http://10.59.192.11:81/stream` |

## Optional Python gateway

The gateway requires Python 3.10 or later. If you changed the camera IPs, update `CAMERA_FOLDERS` in [gateway/capture.py](gateway/capture.py) and the `--host` value below.

Run this command from the project root to save one snapshot from camera 1 to `gateway/images1/`.

```sh
python gateway/capture.py --host 10.59.192.11 --once --dir
```

Omit `--once` to capture every 10 seconds. Each camera folder keeps the 10 most recent images.

To forward snapshots, run [gateway_receive.py](gateway/gateway_receive.py) on the server with `--bind <server-ip>`, then run [gateway_send.py](gateway/gateway_send.py) on the gateway computer with `--receiver <server-ip>`.
