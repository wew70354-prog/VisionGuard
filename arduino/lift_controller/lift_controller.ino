// 升降台簡易控制：Arduino Uno + L298N（序列埠 115200）
//   u 1   往上 1 秒
//   d 1   往下 1 秒（轉一下、停一下，放慢下降）
//   t     一鍵升到頂（u 5 秒）
//   b     一鍵降到底（d 9 秒）
//   p 80  往上的力道改成 80%（10-100，預設 60，重開機會回預設）
//   w 15  往上的速度改成 15%（10-100，預設 100 = 連續全速；調低就變成「通電一下、停一下」）。實測 100→4.5 秒、50→約5 秒、25→7 秒到頂（不成比例）
//         速度調得很慢時 t 會超過單次上限被拒絕，改用 u <實測秒數+0.5>（橋接的 --up-full 就是這樣做）
//   s     立刻停
// 單次最多：往上 35 秒、往下 11 秒（全程實測：上到頂約 u 4.5、下到底約 d 9.5）。開機不會動，只有收到指令才動。
//
// 接線（拔掉 ENA、ENB 跳帽，GND 要共地）：
//   A 路：D10 → ENA、D8 → IN1（往下）、D9 → IN2（往上）
//   B 路：D5  → ENB、D7 → IN3（往下）、D6 → IN4（往上）
// A、B 兩路同方向同時動，馬達接哪一路都可以。
// 序列埠回應用英文，避免終端機中文亂碼。

const uint8_t PIN_ENA = 10, PIN_IN1 = 8, PIN_IN2 = 9;
const uint8_t PIN_ENB = 5, PIN_IN3 = 7, PIN_IN4 = 6;
const float MAX_UP_SECONDS = 35.0;             // 單次往上最長秒數（使用者要求往上跑 30 秒）
const float MAX_DOWN_SECONDS = 11.0;           // 實測全程往下 9.5 秒（分段放慢）
const float FULL_UP_AT_FULL_SPEED = 4.5;       // 全速（w 100）從底到頂的實測秒數；t 會依 w 放大，再加 0.5 秒餘裕（到頂會自己停）
const float FULL_DOWN_SECONDS = 9.0;           // b 一鍵到底：停 350 毫秒後預估全程約 8.5 秒 + 0.5 秒餘裕（要實測；到底會自己停）
uint8_t upPwm = 153;                          // 往上的力道 60%（0-255），用 p 指令可隨時改
uint8_t upSpeed = 100;                         // 往上的速度 %，用 w 指令改；低於 100 就脈衝式通電
const unsigned long UP_PERIOD_MS = 200;        // 往上脈衝一個週期（通電比例 = upSpeed %）
const uint8_t DOWN_PWM = 102;                  // 往下 40%
const unsigned long DOWN_ON_MS = 100;          // 下降太快就把 DOWN_OFF_MS 拉長
const unsigned long DOWN_OFF_MS = 350;           // 原本 400（全程 9.5 秒）；縮短停的時間讓下降快一點

char moving = 0;                               // 0 = 停，'u' 或 'd'
unsigned long startMs, runMs;
char line[16];
uint8_t len = 0;

void setPwm(uint8_t pwm) {
  analogWrite(PIN_ENA, pwm);
  analogWrite(PIN_ENB, pwm);
}

void stopMotor() {
  setPwm(0);
  digitalWrite(PIN_IN1, LOW);
  digitalWrite(PIN_IN2, LOW);
  digitalWrite(PIN_IN3, LOW);
  digitalWrite(PIN_IN4, LOW);
  moving = 0;
}

void help() {
  Serial.println(F("? t = top, b = bottom, u 1 = up (max 35 s), d 1 = down (max 11 s), s = stop, p 80 = up power, w 15 = up speed"));
}

void handle(char *s) {
  char d = tolower(s[0]);
  char *end = s;
  double seconds = 0;
  if ((d == 't' || d == 'b') && s[1] == '\0') {  // 一鍵到頂／到底
    seconds = d == 't' ? FULL_UP_AT_FULL_SPEED * 100 / upSpeed + 0.5 : FULL_DOWN_SECONDS;
    d = d == 't' ? 'u' : 'd';
    end = s + 1;                               // 指到結尾的 '\0'，後面的檢查才會過
  } else if ((d == 'u' || d == 'd' || d == 'p' || d == 'w') && s[1] == ' ') {
    seconds = strtod(s + 2, &end);
  }
  if (d == 'p') {                              // p 60 = 往上力道 60%
    if (!(seconds >= 10 && seconds <= 100) || *end != '\0') {
      help();
      return;
    }
    upPwm = seconds * 255 / 100;
    Serial.print(F("UP POWER "));
    Serial.println((int)seconds);
    return;
  }
  if (d == 'w') {                              // w 50 = 往上速度 50%
    if (!(seconds >= 10 && seconds <= 100) || *end != '\0') {
      help();
      return;
    }
    upSpeed = seconds;
    Serial.print(F("UP SPEED "));
    Serial.println((int)seconds);
    return;
  }
  float maxSeconds = d == 'u' ? MAX_UP_SECONDS : MAX_DOWN_SECONDS;
  if (!(seconds > 0 && seconds <= maxSeconds) || *end != '\0') {  // nan、inf 也會被擋掉
    help();
    return;
  }
  if (moving) {                                // 不直接反轉，先停再下指令
    Serial.println(F("BUSY (s = stop)"));
    return;
  }
  moving = d;
  runMs = seconds * 1000;
  startMs = millis();
  digitalWrite(PIN_IN1, d == 'd');
  digitalWrite(PIN_IN2, d == 'u');
  digitalWrite(PIN_IN3, d == 'd');
  digitalWrite(PIN_IN4, d == 'u');
  setPwm(d == 'u' ? upPwm : DOWN_PWM);        // 往上脈衝式時，一開始先通電，之後交給 update()
  Serial.println(d == 'u' ? F("UP") : F("DOWN"));
}

void readSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == 's' || c == 'S') {                // 不用等換行，收到就停
      stopMotor();
      len = 0;
      Serial.println(F("STOP"));
    } else if (c == '\n' || c == '\r') {
      line[len] = '\0';
      if (len > 0) handle(line);
      len = 0;
    } else if (len < sizeof(line) - 1) {
      line[len++] = c;
    }
  }
}

void update() {
  if (!moving) return;
  unsigned long t = millis() - startMs;
  if (t >= runMs) {
    stopMotor();
    Serial.println(F("STOP"));
  } else if (moving == 'd') {
    setPwm(t % (DOWN_ON_MS + DOWN_OFF_MS) < DOWN_ON_MS ? DOWN_PWM : 0);
  } else if (moving == 'u' && upSpeed < 100) {
    setPwm(t % UP_PERIOD_MS < UP_PERIOD_MS * upSpeed / 100 ? upPwm : 0);
  }
}

void setup() {
  const uint8_t pins[] = {PIN_ENA, PIN_IN1, PIN_IN2, PIN_ENB, PIN_IN3, PIN_IN4};
  for (uint8_t p : pins) pinMode(p, OUTPUT);
  stopMotor();
  Serial.begin(115200);
  Serial.println(F("READY  u 1 = up, d 1 = down, s = stop"));
}

void loop() {
  readSerial();
  update();
}
