#include "esp_camera.h"
#include "esp_err.h"
#include "esp_wifi_types.h"
#include <WiFi.h>
#include <atomic>

// Select the camera to flash: 1 = .11, 2 = .22, 3 = .33.
#ifndef CAMERA_ID
#define CAMERA_ID 1
#endif

#if CAMERA_ID == 1
static const IPAddress CAMERA_IP(10, 59, 192, 11);
#elif CAMERA_ID == 2
static const IPAddress CAMERA_IP(10, 59, 192, 22);
#elif CAMERA_ID == 3
static const IPAddress CAMERA_IP(10, 59, 192, 33);
#else
#error "CAMERA_ID must be 1, 2, or 3"
#endif

static const IPAddress WIFI_GATEWAY(10, 59, 192, 86);
static const IPAddress WIFI_SUBNET(255, 255, 255, 0);

//
// WARNING!!! Make sure that you have either selected ESP32 Wrover Module,
//            or another board which has PSRAM enabled
//

// Select camera model
// #define CAMERA_MODEL_WROVER_KIT
// #define CAMERA_MODEL_M5STACK_PSRAM
#define CAMERA_MODEL_AI_THINKER

const char *ssid = "DucHanh";
const char *password = "19052022";

#if defined(CAMERA_MODEL_WROVER_KIT)
#define PWDN_GPIO_NUM -1
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 21
#define SIOD_GPIO_NUM 26
#define SIOC_GPIO_NUM 27

#define Y9_GPIO_NUM 35
#define Y8_GPIO_NUM 34
#define Y7_GPIO_NUM 39
#define Y6_GPIO_NUM 36
#define Y5_GPIO_NUM 19
#define Y4_GPIO_NUM 18
#define Y3_GPIO_NUM 5
#define Y2_GPIO_NUM 4
#define VSYNC_GPIO_NUM 25
#define HREF_GPIO_NUM 23
#define PCLK_GPIO_NUM 22

#elif defined(CAMERA_MODEL_M5STACK_PSRAM)
#define PWDN_GPIO_NUM -1
#define RESET_GPIO_NUM 15
#define XCLK_GPIO_NUM 27
#define SIOD_GPIO_NUM 25
#define SIOC_GPIO_NUM 23

#define Y9_GPIO_NUM 19
#define Y8_GPIO_NUM 36
#define Y7_GPIO_NUM 18
#define Y6_GPIO_NUM 39
#define Y5_GPIO_NUM 5
#define Y4_GPIO_NUM 34
#define Y3_GPIO_NUM 35
#define Y2_GPIO_NUM 32
#define VSYNC_GPIO_NUM 22
#define HREF_GPIO_NUM 26
#define PCLK_GPIO_NUM 21

#elif defined(CAMERA_MODEL_AI_THINKER)
#define PWDN_GPIO_NUM 32
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 0
#define SIOD_GPIO_NUM 26
#define SIOC_GPIO_NUM 27

#define Y9_GPIO_NUM 35
#define Y8_GPIO_NUM 34
#define Y7_GPIO_NUM 39
#define Y6_GPIO_NUM 36
#define Y5_GPIO_NUM 21
#define Y4_GPIO_NUM 19
#define Y3_GPIO_NUM 18
#define Y2_GPIO_NUM 5
#define VSYNC_GPIO_NUM 25
#define HREF_GPIO_NUM 23
#define PCLK_GPIO_NUM 22

#else
#error "Camera model not selected"
#endif

bool startCameraServer();
bool stopCameraServer();

enum class WifiState { Waiting, Connecting, Online };

static constexpr unsigned long WIFI_CONNECT_TIMEOUT_MS = 15000;
static constexpr unsigned long WIFI_RETRY_INTERVAL_MS = 5000;
static constexpr unsigned long WEB_RETRY_INTERVAL_MS = 5000;

static WifiState wifiState = WifiState::Waiting;
static unsigned long wifiStateSince = 0;
static unsigned long lastWebAttempt = 0;
static std::atomic<uint8_t> lastWifiDisconnectReason{0};
static IPAddress activeIp;
static bool cameraReady = false;
static bool webReady = false;

static void logWifiFailure(wl_status_t status)
{
  const uint8_t reason = lastWifiDisconnectReason.load(std::memory_order_relaxed);
  if (status == WL_IDLE_STATUS || status == WL_CONNECTED)
  {
    Serial.println("[WiFi] Joined the network but IPv4 is not ready. Check the static IP configuration.");
  }
  else if (reason != 0)
  {
    Serial.printf("[WiFi] Disconnect reason: %s (%u).\n",
                  WiFi.disconnectReasonName(static_cast<wifi_err_reason_t>(reason)), reason);
    if (reason == WIFI_REASON_NO_AP_FOUND)
    {
      Serial.println("[WiFi] Check that the SSID is correct and the 2.4 GHz hotspot is on.");
    }
    else if (reason == WIFI_REASON_AUTH_FAIL || reason == WIFI_REASON_AUTH_EXPIRE ||
             reason == WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT || reason == WIFI_REASON_HANDSHAKE_TIMEOUT)
    {
      Serial.println("[WiFi] Check the password and hotspot security settings.");
    }
  }
  else
  {
    Serial.printf("[WiFi] No disconnect reason reported (status %d). Check the SSID and hotspot settings.\n", status);
  }
}

static void scheduleWifiRetry()
{
  wifiState = WifiState::Waiting;
  wifiStateSince = millis();
  Serial.printf("[WiFi] Retrying in %lu seconds.\n", WIFI_RETRY_INTERVAL_MS / 1000);
}

static void startWifiAttempt()
{
  lastWifiDisconnectReason.store(0, std::memory_order_relaxed);
  if (!WiFi.mode(WIFI_STA))
  {
    Serial.println("[WiFi] Could not enable station mode.");
    scheduleWifiRetry();
    return;
  }

  if (!WiFi.config(CAMERA_IP, WIFI_GATEWAY, WIFI_SUBNET))
  {
    Serial.printf("[WiFi] Could not configure static IP %s.\n", CAMERA_IP.toString().c_str());
    scheduleWifiRetry();
    return;
  }

  wifiState = WifiState::Connecting;
  wifiStateSince = millis();
  Serial.printf("[WiFi] Connecting camera %d to \"%s\" with static IP %s (timeout %lu seconds).\n",
                CAMERA_ID, ssid, CAMERA_IP.toString().c_str(), WIFI_CONNECT_TIMEOUT_MS / 1000);
  WiFi.begin(ssid, password);
}

static void serviceWifi()
{
  const unsigned long now = millis();
  const wl_status_t status = WiFi.status();
  const IPAddress ip = WiFi.localIP();
  if (status == WL_CONNECTED && ip != IPAddress(0, 0, 0, 0))
  {
    const bool addressChanged = wifiState != WifiState::Online || ip != activeIp;
    if (addressChanged)
    {
      webReady = false;
      wifiState = WifiState::Online;
      activeIp = ip;
      Serial.printf("[WiFi] Connected to \"%s\". IP: %s (RSSI %ld dBm).\n",
                    ssid, ip.toString().c_str(), static_cast<long>(WiFi.RSSI()));
    }

    if (!webReady && (addressChanged || now - lastWebAttempt >= WEB_RETRY_INTERVAL_MS))
    {
      webReady = startCameraServer();
      lastWebAttempt = millis();
      if (webReady && WiFi.status() == WL_CONNECTED && WiFi.localIP() == ip)
      {
        Serial.printf("[WEB] Camera ready at http://%s/\n", ip.toString().c_str());
      }
      else if (!webReady)
      {
        Serial.printf("[WEB] Startup failed. Retrying in %lu seconds.\n", WEB_RETRY_INTERVAL_MS / 1000);
      }
    }
  }
  else if (wifiState == WifiState::Online ||
           (wifiState == WifiState::Connecting && now - wifiStateSince >= WIFI_CONNECT_TIMEOUT_MS))
  {
    const bool wasOnline = wifiState == WifiState::Online;
    Serial.println(wasOnline ? "[WiFi] Connection lost. Camera web server is going offline."
                            : "[WiFi] Connection attempt timed out.");
    logWifiFailure(status);
    scheduleWifiRetry();
    WiFi.disconnect(false, false);
    if (wasOnline)
    {
      stopCameraServer();
      webReady = false;
    }
  }
  else if (wifiState == WifiState::Waiting && now - wifiStateSince >= WIFI_RETRY_INTERVAL_MS)
  {
    startWifiAttempt();
  }
}

void setup()
{
  Serial.begin(115200);
  Serial.println();

  // Leave optional fields, including the JPEG buffer size override, at driver defaults.
  camera_config_t config{};
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;
  config.pin_d0 = Y2_GPIO_NUM;
  config.pin_d1 = Y3_GPIO_NUM;
  config.pin_d2 = Y4_GPIO_NUM;
  config.pin_d3 = Y5_GPIO_NUM;
  config.pin_d4 = Y6_GPIO_NUM;
  config.pin_d5 = Y7_GPIO_NUM;
  config.pin_d6 = Y8_GPIO_NUM;
  config.pin_d7 = Y9_GPIO_NUM;
  config.pin_xclk = XCLK_GPIO_NUM;
  config.pin_pclk = PCLK_GPIO_NUM;
  config.pin_vsync = VSYNC_GPIO_NUM;
  config.pin_href = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn = PWDN_GPIO_NUM;
  config.pin_reset = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  // Allocate buffers for the largest frame size used on this board.
  const bool hasPsram = psramFound();
  if (hasPsram)
  {
    config.frame_size = FRAMESIZE_UXGA;
    config.jpeg_quality = 10;
    config.fb_count = 2;
    config.fb_location = CAMERA_FB_IN_PSRAM;
    config.grab_mode = CAMERA_GRAB_LATEST;
  }
  else
  {
    config.frame_size = FRAMESIZE_SVGA;
    config.jpeg_quality = 12;
    config.fb_count = 1;
    config.fb_location = CAMERA_FB_IN_DRAM;
    config.grab_mode = CAMERA_GRAB_WHEN_EMPTY;
  }

  // camera init
  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK)
  {
    Serial.printf("[CAMERA] Initialization failed: %s (0x%x). Web server unavailable.\n",
                  esp_err_to_name(err), static_cast<unsigned>(err));
    return;
  }

  // drop down frame size for higher initial frame rate
  sensor_t *s = esp_camera_sensor_get();
  s->set_framesize(s, FRAMESIZE_QVGA);

  cameraReady = true;
  Serial.printf("[CAMERA] Initialized at QVGA. Frame buffers: %u in %s.\n",
                static_cast<unsigned>(config.fb_count), hasPsram ? "PSRAM" : "DRAM");
  WiFi.persistent(false);
  WiFi.setAutoReconnect(false);
  WiFi.onEvent([](WiFiEvent_t, WiFiEventInfo_t info) {
    lastWifiDisconnectReason.store(info.wifi_sta_disconnected.reason, std::memory_order_relaxed);
  }, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  startWifiAttempt();
}

void loop()
{
  if (cameraReady)
  {
    serviceWifi();
  }
  delay(50);
}
