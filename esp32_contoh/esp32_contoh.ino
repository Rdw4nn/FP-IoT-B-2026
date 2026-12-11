// ESP32-C3 SuperMini: kirim 6 sensor ke server tiap 1 detik + kontrol POMPA/FAN di GPIO10.
// Pin sesuai PCB: SDA=GPIO6, SCL=GPIO7, PIN_RELAY=GPIO10 (aktif HIGH -> Q3 NPN -> Relay K1).
// ADS1 0x48 (S1-S4), ADS2 0x49 (S5-S6).
#include <WiFi.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <Adafruit_ADS1X15.h>

const char* SSID = "NAMA_WIFI";
const char* PASS = "PW_WIFI";
const char* SERVER = "http://IPv4_ADDRESS:8000/api/readings";   // GANTI ke IPv4 Wi-Fi laptop

const int PIN_SDA   = 6;
const int PIN_SCL   = 7;
const int PIN_RELAY = 10;   // Relay pompa/fan (aktif HIGH, default MATI)

Adafruit_ADS1115 ads1, ads2;
bool relayOn = false;

void setPompa(bool nyala) {
  if (relayOn == nyala) return;
  relayOn = nyala;
  digitalWrite(PIN_RELAY, relayOn ? HIGH : LOW);
  Serial.println(relayOn ? "POMPA: ON (HIGH)" : "POMPA: OFF (LOW)");
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_RELAY, OUTPUT);
  digitalWrite(PIN_RELAY, LOW);   // Pompa/fan MATI di awal

  Wire.begin(PIN_SDA, PIN_SCL);
  ads1.begin(0x48);
  ads2.begin(0x49);
  ads1.setGain(GAIN_ONE);
  ads2.setGain(GAIN_ONE);         // +-4.096 V

  WiFi.begin(SSID, PASS);
  while (WiFi.status() != WL_CONNECTED) delay(300);
  Serial.print("WiFi OK, IP: ");
  Serial.println(WiFi.localIP());
}

void loop() {
  float v[6] = {
    ads1.computeVolts(ads1.readADC_SingleEnded(0)),
    ads1.computeVolts(ads1.readADC_SingleEnded(1)),
    ads1.computeVolts(ads1.readADC_SingleEnded(2)),
    ads1.computeVolts(ads1.readADC_SingleEnded(3)),
    ads2.computeVolts(ads2.readADC_SingleEnded(0)),
    ads2.computeVolts(ads2.readADC_SingleEnded(1))
  };

  char body[200];
  snprintf(body, sizeof(body),
    "{\"device_id\":\"esp32-enose\",\"s1\":%.4f,\"s2\":%.4f,\"s3\":%.4f,\"s4\":%.4f,\"s5\":%.4f,\"s6\":%.4f}",
    v[0], v[1], v[2], v[3], v[4], v[5]);

  HTTPClient http;
  http.begin(SERVER);
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(body);
  if (code == 200) {
    String resp = http.getString();
    bool fanOn = resp.indexOf("\"fan\":true") >= 0;
    setPompa(fanOn);
  }
  Serial.printf("POST %d | POMPA=%s\n", code, relayOn ? "ON" : "OFF");
  http.end();
  delay(1000);
}
