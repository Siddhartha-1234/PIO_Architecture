// pio_bridge.ino: one ESP32 firmware for all protocol experiments.
//
// The ESP32 plays two roles at once:
//   HOST  : talks SPI to the PIO engine (like the RP2350 will)   -> commands x, load, set, run, push, read, status, clrirq
//   DEVICE: plays the other end of the protocol with hardware-timed peripherals
//           (RMT pulse generator / capture, GPIO, open-drain)    -> commands pulses, cap, capget, gpio, quad
//
// You type commands in the Serial Monitor (115200 baud, "Newline"), or Python (lab/bridge.py) sends them.
// Every command ends with a line "ok" or "err <reason>". Words and bytes are hex, everything else decimal.
//
// Wiring (one time, used by every protocol):
//   SPI to the engine : GPIO 5 -> JA1 CS_n, 18 -> JA2 SCK, 23 -> JA3 MOSI, 19 <- JA4 MISO, GND -- JA5
//   Device harness    : GPIO 26 -> JXADC1 (engine pin 15)   GPIO 27 -> JXADC2 (engine pin 16)
//                       GPIO 34 <- JC1 (engine pin 8)       GPIO 35 <- JC2 (engine pin 9)
//                       GPIO 32 <- JC3 (engine pin 10)
//                       GPIO 25 -- JB1 (engine pin 0)  open-drain, the FPGA's pull-up (no resistor needed)
//                       GPIO 33 -- JB2 (engine pin 1)  open-drain, the FPGA's pull-up (no resistor needed)
//   Camera only (protocol 20), 7 more wires: GPIO 4 -> JB3, 13 -> JB4, 14 -> JB7, 16 -> JB8, 17 -> JB9,
//                       21 -> JB10, 22 -> JXADC3 (engine pin 17)

#include <SPI.h>
#include "soc/gpio_reg.h"

const int PIN_SCK = 18, PIN_MISO = 19, PIN_MOSI = 23, PIN_CS = 5;
uint32_t spiHz = 1000000;

// ---------------------------------------------------------------------
// SPI link to the engine
// ---------------------------------------------------------------------
void xfer(const uint8_t *tx, uint8_t *rx, int n) {
  SPI.beginTransaction(SPISettings(spiHz, MSBFIRST, SPI_MODE0));
  digitalWrite(PIN_CS, LOW);
  delayMicroseconds(1);
  for (int i = 0; i < n; i++) rx[i] = SPI.transfer(tx[i]);
  delayMicroseconds(1);
  digitalWrite(PIN_CS, HIGH);
  SPI.endTransaction();
  delayMicroseconds(2);
}
void writeInstr(uint8_t a, uint16_t ins) { uint8_t t[4] = {0x01, a, (uint8_t)(ins >> 8), (uint8_t)ins}, r[4]; xfer(t, r, 4); }
void setting(uint8_t sm, uint8_t sel, uint16_t v) { uint8_t t[5] = {0x02, sm, sel, (uint8_t)(v >> 8), (uint8_t)v}, r[5]; xfer(t, r, 5); }
void runMask(uint8_t m) { uint8_t t[2] = {0x03, m}, r[2]; xfer(t, r, 2); }
void pushWord(uint8_t sm, uint16_t w) { uint8_t t[4] = {0x04, sm, (uint8_t)(w >> 8), (uint8_t)w}, r[4]; xfer(t, r, 4); }
uint16_t readWord(uint8_t sm) { uint8_t t[4] = {0x05, sm, 0, 0}, r[4]; xfer(t, r, 4); return ((uint16_t)r[2] << 8) | r[3]; }
uint8_t status() { uint8_t t[2] = {0x06, 0x00}, r[2]; xfer(t, r, 2); return r[1]; }
void clearIrq(uint8_t m) { uint8_t t[2] = {0x07, m}, r[2]; xfer(t, r, 2); }

// Attention (engine V3): while CS is high, MISO is high when the image asked for service (setting 0002). Only valid after
// the chip's synchroniser has seen CS go high: xfer() already waits 2 us after every transaction.
bool attention() { return digitalRead(PIN_CS) && digitalRead(PIN_MISO); }
bool waitAttention(uint32_t ms) {
  uint32_t t0 = millis();
  while (!attention()) if (millis() - t0 >= ms) return false;
  return true;
}
// Fast read (0B) of one receive queue into w, driven by the attention level. A slow poll of the status is kept as a watchdog, so a
// missing or stuck level costs time, not data. Every word the chip announces is kept: it has been popped.
int drain(uint8_t sm, uint16_t *w, int most, uint32_t ms, uint32_t *served) {
  uint32_t keepHz = spiHz, t0 = millis(), tPoll = millis();
  int n = 0;
  *served = 0;
  spiHz = 4000000;
  while (n < most && millis() - t0 < ms) {
    if (!attention() && millis() - tPoll < 20) continue;
    tPoll = millis();
    int k = most - n < 8 ? most - n : 8;
    uint8_t t[26] = {0x0B, sm}, r[26];
    xfer(t, r, 2 + 3 * k);
    for (int i = 0; i < k; i++)
      if (r[2 + 3 * i] & (sm ? 0x08 : 0x02)) w[n++] = (uint16_t)r[3 + 3 * i] << 8 | r[4 + 3 * i];
    (*served)++;
  }
  spiHz = keepHz;
  return n;
}

uint8_t txFullBit(uint8_t sm) { return sm ? 0x04 : 0x01; }
uint8_t rxDataBit(uint8_t sm) { return sm ? 0x08 : 0x02; }

// Fast write to the transmit queue (command 0C, engine v2.1 and later), at 4 MHz SPI like the USB code.
// Many words per transaction, 2 bytes each instead of 4 bytes plus a status poll. The chip answers the
// number of free places on every byte. A word was taken exactly if the answer on its lo byte is not 0.
// After the first refused word the chip refuses the rest of the transaction, so stop there and send that
// word again in a new transaction. Returns the number of words taken (n unless ms ran out).
const uint32_t FAST_HZ = 4000000;
uint8_t versionFast() {
  uint32_t keepHz = spiHz;
  uint8_t t[2] = {0x0A, 0}, r[2];
  spiHz = FAST_HZ;
  xfer(t, r, 2);
  spiHz = keepHz;
  return r[1];
}
int pushFast(uint8_t sm, const uint16_t *w, int n, uint32_t ms) {
  uint32_t keepHz = spiHz, t0 = millis();
  int i = 0;
  spiHz = FAST_HZ;
  while (i < n && millis() - t0 < ms) {
    if (status() & txFullBit(sm)) continue;        // full: wait instead of sending a word that is refused
    SPI.beginTransaction(SPISettings(spiHz, MSBFIRST, SPI_MODE0));
    digitalWrite(PIN_CS, LOW);
    delayMicroseconds(1);
    SPI.transfer(0x0C);
    SPI.transfer(sm);
    while (i < n) {
      SPI.transfer((uint8_t)(w[i] >> 8));
      if (SPI.transfer((uint8_t)w[i]) == 0) break;  // refused: queue full, this word again later
      i++;
    }
    delayMicroseconds(1);
    digitalWrite(PIN_CS, HIGH);
    SPI.endTransaction();
    delayMicroseconds(2);
  }
  spiHz = keepHz;
  return i;
}

// ---------------------------------------------------------------------
// Device side: RMT pulse generator and capture (10 MHz = 0.1 us resolution)
// ---------------------------------------------------------------------
const uint32_t RMT_HZ = 10000000;
const int MAX_SYM = 256;
rmt_data_t sym[MAX_SYM];
size_t capCount = 0;
int capPin = -1;

enum BridgeMode { PM_NONE, PM_RMT_TX, PM_RMT_RX, PM_GPIO };
BridgeMode pinMode_[40];

void releasePin(int pin) {
  if (pinMode_[pin] == PM_RMT_TX || pinMode_[pin] == PM_RMT_RX) rmtDeinit(pin);
  pinMode_[pin] = PM_NONE;
}

// Append one level for "ticks" (0.1 us units), splitting long levels into several symbols
int symCount; bool halfUsed;
bool addLevel(int level, uint32_t ticks) {
  while (ticks > 0) {
    uint32_t t = ticks > 32767 ? 32767 : ticks;
    ticks -= t;
    if (!halfUsed) {
      if (symCount >= MAX_SYM) return false;
      sym[symCount].level0 = level; sym[symCount].duration0 = t;
      sym[symCount].level1 = level; sym[symCount].duration1 = 0;
      halfUsed = true;
    } else {
      sym[symCount].level1 = level; sym[symCount].duration1 = t;
      symCount++;
      halfUsed = false;
    }
  }
  return true;
}

// ---------------------------------------------------------------------
// Command parsing
// ---------------------------------------------------------------------
char line[1024];
char *tok[200];
int ntok;

void split() {
  ntok = 0;
  char *p = strtok(line, " \t\r\n");
  while (p && ntok < 200) { tok[ntok++] = p; p = strtok(NULL, " \t\r\n"); }
}
uint32_t hx(int i) { return strtoul(tok[i], NULL, 16); }
long dec(int i) { return strtol(tok[i], NULL, 10); }

void ok() { Serial.println("ok"); }
void err(const char *m) { Serial.print("err "); Serial.println(m); }

bool needArgs(int n) {
  if (ntok < n) { err("missing arguments, type help"); return false; }
  return true;
}

void help() {
  Serial.println(
    "ENGINE (SPI host):\n"
    "  x <bytes..>                 raw SPI transaction, prints the reply bytes\n"
    "  load <addr> <w..>           write instructions from addr\n"
    "  set <sm> <sel> <w>          setting: 0 div, 1 pins, 2 exec, 3 wrap, 4 pc\n"
    "  run <mask>                  run mask (hex): 1 = SM0, 2 = SM1, 3 = both\n"
    "  push <sm> <w..>             push words (waits for room, up to 1 s)\n"
    "  rp <mask> <sm> <w..>        run, then push at once\n"
    "  pushf <sm> <w..>            fast push (command 0C, 4 MHz SPI, engine v2.1), up to 1 s\n"
    "  rpf <mask> <sm> <w..>       run, then fast push at once (WS2812 and other streams)\n"
    "  read <sm> <n> <ms>          collect up to n words within ms (polls fast)\n"
    "  status                      status byte\n"
    "  clrirq <mask>               clear IRQ flags\n"
    "  spihz <hz>                  SPI clock (default 1000000; keep <= 6000000)\n"
    "  usb <ms> <4 addresses> [b,x,y..]  serve the USB mouse card (25): descriptors and reports. No list: draw circles\n"
    "DEVICE (protocol peer):\n"
    "  pulses <gpio> <lvl0> <us..> RMT: levels alternate from lvl0, durations in us (0.1 us steps)\n"
    "  cap <gpio> <idle_us>        arm RMT capture (ends after idle_us of no change, max 6500)\n"
    "  capget <ms>                 wait for the capture, print level:us pairs\n"
    "  gpio <gpio> <0|1|od0|od1|in>  drive push-pull, drive open-drain, or read\n"
    "  quad <states> <step_us>     drive A=GPIO26 B=GPIO27 through states (digits 0-3, bit0=A)\n"
    "  stream <sm> <n> <ms> <w..>  push words and read n words at the same time\n"
    "DEVICE RESPONDERS (run on core 0; then start the engine; then devwait):\n"
    "  dev hx711 <ms> <ready_us> <pulses> <sample..>  HX711: PD_SCK 35, DOUT 27 (24-bit hex samples)\n"
    "  dev ow <ms> <rom bits> <scratch bits>  1-Wire slave on 25 (bits <n>:<hex>, wire order)\n"
    "  dev unio <ms> <half_us> <addr> <mem>   UNI/O EEPROM on 25 (mem = hex bytes)\n"
    "  dev biss <ms> <ack> <bits>             BiSS C encoder: MA 35, SLO 27\n"
    "  dev sht <ms> <conv_ms> <b1> <b2> <b3>  SHT1x: SCK 35, DATA 25\n"
    "  dev pdm <ms> <bits>                    PDM mic: CLK 35, DATA 27\n"
    "  dev sd <ms>                            SD card CMD line: CLK 34, CMD 25\n"
    "  dev i2s <ms> <nbits>                   I2S receiver: BCLK 34, WS 35, SD 32\n"
    "  dev i3c <ms>                           I3C target: SDA 25, SCL 33 (ACKs 7E/W)\n"
    "  dev spis <ms> <mode> <bits>            SPI target: SCK 34, CS 35, MOSI 32, MISO 27\n"
    "  dev spim <ms> <mode> <half_us> <bits>  SPI controller: SCK 26, MOSI 27, CS 22, MISO 34\n"
    "  dev i2c <ms> <addr> <stretch_us> <stops>  I2C register device: SDA 25, SCL 33\n"
    "  dev usbh <ms> <addr> <reports>         play the PC on a USB low-speed bus: D+ 4, D- 13\n"
    "  dev cam <ms> <half_us> <lines> <per_line> <start_ms> <bytes>  camera: D 25 33 4 13 14 16 17 21, PCLK 26, HREF 27, VSYNC 22\n"
    "  dev ps2 <ms> <half_us> <commands> <frames..>  PS/2 keyboard: DATA 25, CLK 33 (11-bit hex frames)\n"
    "  dev jtag <ms> <idcode>                 JTAG TAP: TCK 32, TMS 34, TDI 35, TDO 26\n"
    "  dev swd <ms> <idcode> <first_ack>      SWD debug port: SWCLK 32, SWDIO 25\n"
    "  dev can <ms> <bits|-> <join> <frames> <ack>  CAN bus and second node, 125 kbit/s: TXD 34, RXD 26\n"
    "  devwait <ms>                           wait for the responder, print its log"
    "  attn <ms> | drain <sm> <words> <ms>   engine V3: wait for attention, read a queue with it\n"
    "  ping | help");
}

// ---------------------------------------------------------------------
// DEVICE RESPONDERS for the two-way protocols (dev <name> ...).
//
// A responder runs as a task on CORE 0. Core 1 keeps running this command loop and the SPI host, so the
// host can push and read engine words while the device answers. A responder waits for its start condition
// with interrupts ON (checking devStop and its deadline), then handles one transaction with interrupts OFF
// on core 0 (exact timing, about 0.1-0.5 us reaction; every busy-wait inside has a cycle-counter timeout,
// and no interrupts-off window lasts near the 300 ms interrupt watchdog).
// Usage: dev <name> <timeout_ms> <args..>  ->  start engine / push / read  ->  devwait <ms>  (prints the log)
// Bits on the command line are "<n>:<hex>", the n low bits of the hex number, sent MSB first.
// ---------------------------------------------------------------------
#include "esp_cpu.h"
#include "esp_timer.h"
#include "driver/gpio.h"
#include <stdarg.h>

#define FAST inline __attribute__((always_inline))   // never a separate copy in slow flash
static uint32_t cpuMHz = 240;
static FAST uint32_t cc() { return esp_cpu_get_cycle_count(); }
static FAST uint32_t usCc(uint32_t us) { return us * cpuMHz; }

// GPIO 0-31 and 32-39 live in different registers
static FAST int rd(int p) {
  return p < 32 ? (REG_READ(GPIO_IN_REG) >> p) & 1 : (REG_READ(GPIO_IN1_REG) >> (p - 32)) & 1;
}
static FAST void wr(int p, int v) {
  if (p < 32) REG_WRITE(v ? GPIO_OUT_W1TS_REG : GPIO_OUT_W1TC_REG, 1u << p);
  else REG_WRITE(v ? GPIO_OUT1_W1TS_REG : GPIO_OUT1_W1TC_REG, 1u << (p - 32));
}
// Open-drain pins are set to GPIO_MODE_INPUT_OUTPUT_OD: writing 0 pulls low, writing 1 releases
static FAST void odLow(int p) { wr(p, 0); }
static FAST void odRel(int p) { wr(p, 1); }

// IRAM_ATTR: code in flash is loaded through a cache, and the first use of a function can take several us.
// The first I2C ACK came 6.5 us late on the board because of that (20 Dec).
static bool IRAM_ATTR waitPin(int p, int v, uint32_t toUs) {           // interrupts off: cycle-counter timeout
  uint32_t t0 = cc(), lim = usCc(toUs);
  while (rd(p) != v) if ((uint32_t)(cc() - t0) > lim) return false;
  return true;
}
static bool IRAM_ATTR edgeCc(int p, bool rising, uint32_t toUs) {
  return waitPin(p, rising ? 0 : 1, toUs) && waitPin(p, rising ? 1 : 0, toUs);
}
static FAST void untilCc(uint32_t t) { while ((int32_t)(cc() - t) < 0) {} }
static FAST void delayCc(uint32_t us) { untilCc(cc() + usCc(us)); }

static volatile bool devBusy = false, devStop = false;
static int64_t devDeadline;
static bool idleWait(int p, int v) {                         // interrupts on: stop flag and deadline
  while (rd(p) != v) if (devStop || esp_timer_get_time() > devDeadline) return false;
  return true;
}
static bool idleDelay(uint32_t us) {
  int64_t end = esp_timer_get_time() + us;
  while (esp_timer_get_time() < end) if (devStop || esp_timer_get_time() > devDeadline) return false;
  return true;
}
#define CRIT_BEGIN() portDISABLE_INTERRUPTS()
#define CRIT_END()   portENABLE_INTERRUPTS()

static char devLog[3072];
static int devLogLen = 0;
static void dlog(const char *fmt, ...) {
  va_list a; va_start(a, fmt);
  int room = (int)sizeof(devLog) - devLogLen;
  int n = vsnprintf(devLog + devLogLen, room, fmt, a);
  va_end(a);
  if (n > 0) devLogLen += (n < room ? n : room - 1);
}

// Arguments, parsed on core 1 before the task starts
static long devI[8];
static uint8_t devBits[2][160]; static int devNBits[2];
static uint8_t devBytes[64]; static int devNBytes;
static uint32_t devVals[16]; static int devNVals;
static int devPins[12], devNPins;

static int parseBits(const char *s, uint8_t *out, int max) {      // "<n>:<hex>" -> bits, MSB first
  const char *c = strchr(s, ':');
  if (!c) return -1;
  int n = atoi(s), L = strlen(c + 1);
  if (n < 0 || n > max) return -1;
  for (int i = 0; i < n; i++) {
    int pos = n - 1 - i, d = L - 1 - pos / 4;
    if (d < 0) { out[i] = 0; continue; }
    char ch = toupper(c[1 + d]);
    int v = isdigit(ch) ? ch - '0' : ch - 'A' + 10;
    out[i] = (v >> (pos % 4)) & 1;
  }
  return n;
}
static int parseBytes(const char *s, uint8_t *out, int max) {
  int L = strlen(s), n = 0;
  for (int i = 0; i + 1 < L && n < max; i += 2) { char t[3] = {s[i], s[i + 1], 0}; out[n++] = strtoul(t, NULL, 16); }
  return n;
}
static void bitsHex(const uint8_t *b, int n, char *out) {           // bits MSB first -> hex of the n-bit value
  int nd = (n + 3) / 4;
  for (int d = 0; d < nd; d++) {
    int v = 0;
    for (int k = 0; k < 4; k++) {
      int pos = (nd - 1 - d) * 4 + (3 - k), i = n - 1 - pos;
      v = (v << 1) | (i >= 0 && i < n ? b[i] : 0);
    }
    out[d] = "0123456789ABCDEF"[v];
  }
  out[nd] = 0;
}

static void devPin(int p, gpio_mode_t m, int level) {
  if (pinMode_[p] != PM_GPIO) { releasePin(p); pinMode_[p] = PM_GPIO; }
  gpio_reset_pin((gpio_num_t)p);
  if (m != GPIO_MODE_INPUT) gpio_set_level((gpio_num_t)p, level);
  gpio_set_direction((gpio_num_t)p, m);
  if (m != GPIO_MODE_INPUT) gpio_set_level((gpio_num_t)p, level);
  devPins[devNPins++] = p;
}
static void devPinsRelease() {
  for (int i = 0; i < devNPins; i++) { gpio_reset_pin((gpio_num_t)devPins[i]); gpio_set_direction((gpio_num_t)devPins[i], GPIO_MODE_INPUT); }
  devNPins = 0;
}

// ----- 01 HX711: PD_SCK in 35, DOUT out 27. devI[0] = ready delay (us), devI[1] = pulses per sample
//       (24 + gain), devVals = 24-bit samples. The engine may stall with PD_SCK low while its RX queue is
//       full (legal), so the wait for the next pulse is long (20 ms); a sample ends on its pulse count. -----
static void devHx711() {
  for (int s = 0; s < devNVals; s++) {
    wr(27, 1);
    if (!idleDelay(devI[0])) break;
    uint32_t v = devVals[s];
    wr(27, 0);                                          // ready
    if (!idleWait(35, 0) || !idleWait(35, 1)) { dlog("hx711 no clock\n"); break; }
    CRIT_BEGIN();
    int k = 0;
    for (;;) {
      k++;
      wr(27, k <= 24 ? (v >> (24 - k)) & 1 : 1);       // valid after the rising edge
      if (k >= devI[1] || !waitPin(35, 0, 200) || !waitPin(35, 1, 20000)) break;
    }
    waitPin(35, 0, 200);
    CRIT_END();
    dlog("hx711 sample %06lX pulses %d\n", (unsigned long)v, k);
  }
  wr(27, 1);
}

// ----- 02 1-Wire: DQ 25 open-drain. devBits[0] = ROM, devBits[1] = scratchpad (wire order) -----
static void devOw() {
  int state = 0, resets = 0, nsend = 0, isend = 0, nb = 0, nrx = 0;
  const uint8_t *send = NULL;
  uint8_t byte = 0, rx[48];
  while (idleWait(25, 0)) {                             // a falling edge starts activity
    CRIT_BEGIN();
    for (;;) {
      uint32_t t0 = cc();
      bool recv = isend >= nsend;
      int lv = 1;
      if (!recv) {
        if (!send[isend++]) { odLow(25); untilCc(t0 + usCc(30)); odRel(25); }
      } else {
        untilCc(t0 + usCc(30));
        lv = rd(25);
      }
      waitPin(25, 1, 2000);
      if ((cc() - t0) / cpuMHz >= 300) {                // reset pulse: answer with presence
        delayCc(20); odLow(25); delayCc(120); odRel(25);
        waitPin(25, 1, 100); delayCc(2);                  // let the pull-up raise the line, or the presence
                                                         // pulse itself is read as a slot (seen on the board)
        resets++; state = 1; nb = 0; byte = 0; nsend = isend = 0;
      } else if (recv) {
        byte |= lv << nb;
        if (++nb == 8) {
          if (nrx < 48) rx[nrx++] = byte;
          if (state == 1 && byte == 0x33) { send = devBits[0]; nsend = devNBits[0]; isend = 0; state = 0; }
          else if (state == 1 && byte == 0xCC) state = 2;
          else if (state == 2 && byte == 0xBE) { send = devBits[1]; nsend = devNBits[1]; isend = 0; state = 0; }
          else state = 0;
          nb = 0; byte = 0;
        }
      }
      if (!waitPin(25, 0, 3000)) break;                 // bus quiet for 3 ms: interrupts back on
    }
    CRIT_END();
  }
  dlog("ow resets %d received", resets);
  for (int i = 0; i < nrx; i++) dlog(" %02X", rx[i]);
  dlog("\n");
}

// ----- 06 UNI/O: SCIO 25 open-drain. devI[0] = half-bit us, devI[1] = start address, devBytes = memory -----
static void devUnio() {
  const uint32_t H = devI[0];
  for (;;) {                                            // standby: high >= 600 us, then the header falls
    if (!idleWait(25, 1)) return;
    int64_t th = esp_timer_get_time();
    if (!idleWait(25, 0)) return;
    if (esp_timer_get_time() - th >= 600) break;
  }
  CRIT_BEGIN();
  const uint32_t T0 = cc();
  auto sample = [&](int k) { untilCc(T0 + usCc(k * H + H / 2)); return rd(25); };
  auto drive = [&](int k, int lv) { untilCc(T0 + usCc(k * H + 1)); if (lv) odRel(25); else odLow(25); };
  auto mbyte = [&](int k) { int v = 0; for (int j = 0; j < 8; j++) { sample(k + 2 * j); v = (v << 1) | sample(k + 2 * j + 1); } return v; };
  auto sak = [&](int k) { drive(k, 0); drive(k + 1, 1); };
  int got[5], k = 1, sent = 0;
  got[0] = mbyte(k); k += 16; sample(k); k += 4;        // 0x55, MAK, NoSAK
  for (int i = 1; i < 5; i++) {
    got[i] = mbyte(k); k += 16; sample(k); sample(k + 1); k += 2;
    if (got[1] == 0xA0) sak(k);
    k += 2;
  }
  int addr = ((got[3] << 8) | got[4]) - devI[1];
  for (int i = 0; i < 16 && devNBytes > 0; i++) {
    int v = devBytes[((addr + i) % devNBytes + devNBytes) % devNBytes];
    for (int j = 0; j < 8; j++) { int b = (v >> (7 - j)) & 1; drive(k, !b); drive(k + 1, b); k += 2; }
    drive(k, 1); sample(k); int mak = sample(k + 1); k += 2;
    sak(k); k += 2; sent++;
    if (!mak) break;
  }
  odRel(25);
  CRIT_END();
  dlog("unio header %02X addr %02X cmd %02X mem %02X%02X sent %d\n", got[0], got[1], got[2], got[3], got[4], sent);
}

// ----- 07 BiSS C: MA in 35, SLO out 27. devI[0] = ack cycles, devBits[0] = CDS..CRC -----
static void devBiss() {
  if (!idleWait(35, 1) || !idleWait(35, 0)) return;   // MA idle high, then the request
  CRIT_BEGIN();
  int r = 0, ack = devI[0], n = devNBits[0];
  while (waitPin(35, 1, 100)) {
    r++;
    if (r == 1) wr(27, 0);                              // ack
    else if (r == 1 + ack) wr(27, 1);                   // start bit
    else if (r > 1 + ack) { int i = r - 2 - ack; wr(27, i < n ? devBits[0][i] : 0); }
    if (!waitPin(35, 0, 100)) break;                    // MA stays high: frame over
  }
  delayCc(20);
  wr(27, 1);                                            // timeout over: ready
  CRIT_END();
  dlog("biss edges %d\n", r);
}

// ----- 11 SHT1x: SCK in 35, DATA 25 open-drain. devI[0] = conversion ms, devBytes = MSB, LSB, CRC -----
static void devSht() {
  for (;;) {                                            // transmission start: DATA falls while SCK is high
    if (!idleWait(25, 0)) return;
    if (rd(35)) break;
    if (!idleWait(25, 1)) return;
  }
  CRIT_BEGIN();
  const uint32_t T = 10000;                             // 10 ms per edge: the engine may wait for the host
  bool okc = waitPin(35, 0, T) && waitPin(35, 1, T) && waitPin(25, 1, T) && waitPin(35, 0, T);
  int cmd = 0;
  for (int i = 0; i < 8 && okc; i++) { okc = edgeCc(35, true, T); cmd = (cmd << 1) | rd(25); }
  if (okc) {
    waitPin(35, 0, T);
    odLow(25);                                          // ACK on the 9th clock
    okc = edgeCc(35, false, T);
    odRel(25);
  }
  CRIT_END();
  if (!okc) { dlog("sht timeout in the command (got %02X)\n", cmd); return; }
  if (!idleDelay(devI[0] * 1000)) return;               // "conversion"
  CRIT_BEGIN();
  bool okd = true;
  for (int b = 0; b < devNBytes && okd; b++) {
    for (int i = 0; i < 8 && okd; i++) {                // first bit = 'ready' (MSB bit 7 = 0)
      if ((devBytes[b] >> (7 - i)) & 1) odRel(25); else odLow(25);
      okd = edgeCc(35, false, T);
    }
    odRel(25);                                          // master's ACK slot
    if (okd) okd = edgeCc(35, false, T);
  }
  odRel(25);
  CRIT_END();
  if (!okd) dlog("sht timeout in the data phase\n");
  dlog("sht command %02X\n", cmd);
}

// ----- 17 I3C target: SDA 25, SCL 33, both open-drain. ACKs the broadcast header 0x7E/W on the 9th clock,
// reads the CCC + T-bit (the PC checks the parity), then checks for STOP (SDA rises while SCL is high). -----
static void devI3c() {
  for (;;) {                                            // START: SDA falls while SCL is high
    if (!idleWait(25, 0)) return;
    if (rd(33)) break;
    if (!idleWait(25, 1)) return;
  }
  CRIT_BEGIN();
  const uint32_t T = 10000;                             // 10 ms per edge
  bool ok = waitPin(33, 0, T);
  int hdr = 0, c9 = 0;
  for (int i = 0; i < 8 && ok; i++) { ok = edgeCc(33, true, T); hdr = (hdr << 1) | rd(25); }
  bool ack = ok && hdr == 0xFC;
  if (ok) { ok = waitPin(33, 0, T); if (ok && ack) odLow(25); }   // ACK while SCL is low ...
  if (ok) ok = edgeCc(33, false, T);                    // ... held through the 9th clock
  odRel(25);
  for (int i = 0; i < 9 && ok; i++) { ok = edgeCc(33, true, T); c9 = (c9 << 1) | rd(25); }
  bool stop = false;
  if (ok) {
    ok = waitPin(33, 0, T) && waitPin(33, 1, T);
    stop = ok && !rd(25) && waitPin(25, 1, T) && rd(33);
  }
  CRIT_END();
  dlog("i3c header %02X ack %d ccc %02X t %d stop %d%s\n", hdr, ack ? 1 : 0, c9 >> 1, c9 & 1, stop ? 1 : 0,
       ok ? "" : " timeout");
}

// ----- 22 SPI target: SCK 34, CS 35, MOSI 32, MISO out 27. devI[0] = mode, devBits[0] = MISO bits -----
static void IRAM_ATTR devSpis() {
  int mode = devI[0], cpol = mode >> 1, cpha = mode & 1, n = devNBits[0], k = 0;
  const uint32_t T = 10000;                             // 10 ms per edge
  uint8_t got[160];
  if (!idleWait(35, 1) || !idleWait(35, 0)) return;     // CS falls
  CRIT_BEGIN();
  int sckIdle = rd(34);
  if (!cpha) wr(27, devBits[0][0]);
  for (; k < n; k++) {
    if (!waitPin(34, !cpol, T)) break;                  // leading edge
    if (cpha) wr(27, devBits[0][k]); else got[k] = rd(32);
    if (!waitPin(34, cpol, T)) break;                   // trailing edge
    if (cpha) got[k] = rd(32); else if (k + 1 < n) wr(27, devBits[0][k + 1]);
  }
  bool up = waitPin(35, 1, T);
  CRIT_END();
  if (k < n) { dlog("spis timeout after %d bits\n", k); return; }
  char h[48]; bitsHex(got, n, h);
  dlog("spis mosi %s idle %d cs_up %d\n", h, sckIdle, up ? 1 : 0);
}

// ----- 23 SPI controller: SCK out 26, MOSI out 27, CS out 22, MISO 34.
//       devI[0] = mode, devI[1] = half period (us), devBits[0] = MOSI bits -----
static void IRAM_ATTR devSpim() {
  int cpol = devI[0] >> 1, cpha = devI[0] & 1, n = devNBits[0];
  uint32_t h = usCc(devI[1]);
  uint8_t got[160];
  if (!idleDelay(200)) return;
  CRIT_BEGIN();
  uint32_t t = cc();
  wr(22, 0);
  untilCc(t += h);
  for (int k = 0; k < n; k++) {
    if (!cpha) {
      wr(27, devBits[0][k]); untilCc(t += h);
      got[k] = rd(34); wr(26, !cpol); untilCc(t += h);  // sample on the leading edge
      wr(26, cpol);
    } else {
      wr(26, !cpol); wr(27, devBits[0][k]); untilCc(t += h);
      got[k] = rd(34); wr(26, cpol); untilCc(t += h);   // sample on the trailing edge
    }
  }
  untilCc(t += h);
  wr(22, 1);
  CRIT_END();
  char x[48]; bitsHex(got, n, x);
  dlog("spim miso %s\n", x);
}

// ----- 24 I2C register device: SDA 25, SCL 33, both open-drain. devI[0] = address, devI[1] = clock stretch (us)
//       before every ACK it sends, devI[2] = number of STOPs to serve. 16 registers; the first byte written is
//       the register pointer, reads continue from it. -----
static const uint32_t I2C_T = 100000;                   // the host may hold SCL low for some ms between segments
enum { I2C_START = 2, I2C_STOP = 3, I2C_TO = 4 };
// idleStop: both lines high for 200 us also counts as STOP. The engine holds SCL low whenever it waits inside a transfer, so a bus that
// rests high is free. Needed where interrupts are on: one can hide the 5 us of the STOP itself (1 run in 30, 22 Dec 2026).
static int IRAM_ATTR i2cBit(uint32_t to = I2C_T, bool idleStop = false) {                                // one clock: 0/1, or START / STOP / timeout
  if (!waitPin(33, 1, to)) return I2C_TO;
  int b = rd(25);
  uint32_t t0 = cc();
  while (rd(33)) {
    int s = rd(25);
    if (s != b && rd(33)) return s ? I2C_STOP : I2C_START;
    if (idleStop && b && (uint32_t)(cc() - t0) > usCc(200)) return I2C_STOP;
    if ((uint32_t)(cc() - t0) > usCc(to)) return I2C_TO;
  }
  return b;
}
static int IRAM_ATTR i2cByte(uint8_t *v) {                        // 0 = a byte, else the event that ended it
  *v = 0;
  for (int i = 0; i < 8; i++) { int b = i2cBit(); if (b > 1) return b; *v = (*v << 1) | b; }
  return 0;
}
static bool IRAM_ATTR i2cClock() { return waitPin(33, 1, I2C_T) && waitPin(33, 0, I2C_T); }
static bool IRAM_ATTR i2cAck() {
  odLow(25); odLow(33); delayCc(devI[1]); odRel(33);
  bool ok = i2cClock();
  odRel(25);
  return ok;
}
static void IRAM_ATTR devI2c() {
  uint8_t mem[16] = {0}, ptr = 0, v = 0, seen[24];
  int stops = 0, ns = 0, ev = 0;
  while (stops < devI[2] && ev != I2C_TO) {
    // The bus is idle here, so any fall of SDA is a START. SCL is not checked: at 400 kHz it follows only
    // 1.3 us later, and with interrupts on we may look too late.
    if (!idleWait(25, 1) || !idleWait(25, 0)) break;
    CRIT_BEGIN();
    ev = I2C_START;
    while (ev == I2C_START) {
      if (!waitPin(33, 0, I2C_T)) { ev = I2C_TO; break; }
      ev = i2cByte(&v);
      if (ev) break;
      if (ns < 24) seen[ns++] = v;
      if (v == (devI[0] << 1)) {                        // write
        bool first = true, ok = i2cAck();
        while (ok && !(ev = i2cByte(&v))) {
          if (ns < 24) seen[ns++] = v;
          if (first) { ptr = v & 15; first = false; } else { mem[ptr] = v; ptr = (ptr + 1) & 15; }
          ok = i2cAck();
        }
        if (!ok) ev = I2C_TO;
      } else {
        if (v == ((devI[0] << 1) | 1)) {                // read
          bool ok = i2cAck();
          int nack = 0;
          while (ok && !nack) {
            for (int i = 7; i >= 0 && ok; i--) { wr(25, (mem[ptr] >> i) & 1); ok = i2cClock(); }
            odRel(25);
            ptr = (ptr + 1) & 15;
            if (ok) { nack = i2cBit(); if (nack > 1) ok = false; }
          }
          if (!ok) { ev = I2C_TO; break; }
        }
        // Not for us, or finished: stay off the bus. After a NACK the PC decides first, which takes about 110 ms
        // over USB: wait longer, and with interrupts on.
        bool ours = v == ((devI[0] << 1) | 1);
        if (!ours) CRIT_END();
        do { ev = i2cBit(ours ? I2C_T : 600000, !ours); } while (ev < 2);
        if (!ours) CRIT_BEGIN();
      }
    }
    odRel(25); odRel(33);
    CRIT_END();
    if (ev == I2C_STOP) stops++;
  }
  odRel(25); odRel(33);
  dlog("i2c mem");
  for (int i = 0; i < 16; i++) dlog(" %02X", mem[i]);
  dlog("\ni2c stops %d bytes", stops);
  for (int i = 0; i < ns; i++) dlog(" %02X", seen[i]);
  dlog("%s\n", ev == I2C_TO ? " timeout" : "");
}

// ----- 16 PDM: CLK in 35, DATA out 27. devBits[0] = pattern (repeats) -----
static void devPdm() {
  int n = devNBits[0], k = 0;
  if (n <= 0) return;
  wr(27, devBits[0][0]);
  if (!idleWait(35, 0) || !idleWait(35, 1)) return;
  CRIT_BEGIN();
  do {
    wr(27, devBits[0][k % n]);
    k++;
    if (!waitPin(35, 0, 300)) break;
  } while (waitPin(35, 1, 300));
  CRIT_END();
  dlog("pdm edges %d\n", k);
}

// ----- 19 SD (CMD line): CLK in 34, CMD 25 open-drain -----
static uint8_t crc7(const uint8_t *b, int n) {
  uint8_t c = 0;
  for (int i = 0; i < n; i++) { int fb = ((c >> 6) & 1) ^ b[i]; c = (c << 1) & 0x7F; if (fb) c ^= 0x09; }
  return c;
}
static void sdResp(uint8_t *r, int idx, uint32_t payload, bool crc) {
  r[0] = 0; r[1] = 0;
  for (int i = 0; i < 6; i++) r[2 + i] = (idx >> (5 - i)) & 1;
  for (int i = 0; i < 32; i++) r[8 + i] = (payload >> (31 - i)) & 1;
  uint8_t c = crc ? crc7(r, 40) : 0x7F;
  for (int i = 0; i < 7; i++) r[40 + i] = (c >> (6 - i)) & 1;
  r[47] = 1;
}
static void devSd() {
  bool app = false;
  int cmds[16], nc = 0;
  uint8_t c[48], r[48];
  for (;;) {
    if (!idleWait(34, 0) || !idleWait(34, 1)) break;    // a CLK rising edge
    if (rd(25)) continue;                               // CMD high: no start bit
    CRIT_BEGIN();
    c[0] = 0;
    bool okc = true;
    for (int i = 1; i < 48 && okc; i++) { okc = edgeCc(34, true, 2000); c[i] = rd(25); }
    int idx = 0; uint32_t arg = 0;
    for (int i = 2; i < 8; i++) idx = (idx << 1) | c[i];
    for (int i = 8; i < 40; i++) arg = (arg << 1) | c[i];
    bool reply = okc && idx != 0;
    if (idx == 8) sdResp(r, 8, arg, true), app = false;
    else if (idx == 55) sdResp(r, 55, 0x00000120, true), app = true;
    else if (idx == 41 && app) sdResp(r, 0x3F, 0xC0FF8000, false), app = false;
    else sdResp(r, idx, 0x00000120, true), app = false;
    if (reply) {
      edgeCc(34, false, 2000); edgeCc(34, false, 2000); // Ncr = 2 clocks
      for (int i = 0; i < 48; i++) { if (r[i]) odRel(25); else odLow(25); edgeCc(34, false, 2000); }
      odRel(25);
    }
    CRIT_END();
    if (nc < 16) cmds[nc++] = okc ? idx : -1;
  }
  dlog("sd commands");
  for (int i = 0; i < nc; i++) dlog(" %d", cmds[i]);
  dlog("\n");
}

// ----- 15 I2S receiver: BCLK 34, WS 35, SD 32 (all in GPIO_IN1). devI[0] = bits to record -----
static void devI2s() {
  static uint8_t ws[160], sd[160];
  int n = 0, want = devI[0] > 160 ? 160 : devI[0];
  if (!idleWait(34, 0) || !idleWait(34, 1)) return;
  CRIT_BEGIN();
  do {
    uint32_t v = REG_READ(GPIO_IN1_REG);
    ws[n] = (v >> 3) & 1; sd[n] = v & 1; n++;
    if (n >= want || !waitPin(34, 0, 500)) break;
  } while (waitPin(34, 1, 500));
  CRIT_END();
  char hw_[48], hs[48];
  bitsHex(ws, n, hw_); bitsHex(sd, n, hs);
  dlog("i2s bits %d %s %s\n", n, hw_, hs);
}

// ----- 20 camera: D0-D7 = 25 33 4 13 14 16 17 21, PCLK 26, HREF 27, VSYNC 22 -----
static const int CAM_D[8] = {25, 33, 4, 13, 14, 16, 17, 21};
static void camData(int v) { for (int i = 0; i < 8; i++) wr(CAM_D[i], (v >> i) & 1); }
static void devCam() {
  const uint32_t H = devI[0];
  int lines = devI[1], per = devI[2], k = 0;
  if (!idleDelay(devI[3] * 1000)) return;               // let the host start the engine
  auto clk = [&](int v) { camData(v); delayCc(H); wr(26, 1); delayCc(H); wr(26, 0); };
  CRIT_BEGIN();
  wr(22, 1); delayCc(50); wr(22, 0); delayCc(50);       // VSYNC pulse: the frame starts at its end
  for (int l = 0; l < lines; l++) {
    clk(0xAA);                                          // blanking clock: HREF low, must be ignored
    wr(27, 1);
    for (int i = 0; i < per && k < devNBytes; i++) clk(devBytes[k++]);
    wr(27, 0);
    clk(0x55);
  }
  camData(0xFF);
  CRIT_END();
  dlog("cam bytes %d\n", k);
}

// ----- 25 USB low speed: this ESP32 plays the PC. D+ = 4, D- = 13. devI[0] = address to give, devI[1] = reports to read.
//       One transaction at a time with interrupts off (under 0.4 ms); everything is sent from prepared levels. -----
#include "usb_pc.h"
static const uint32_t UH_DP = 1u << 4, UH_DM = 1u << 13;
static UsbLevels uhTok, uhData, uhAck;
static uint32_t uhT[140]; static uint8_t uhL[140]; static int uhN;
static uint32_t uhDelay, uhBit;                           // cycles from the end of our packet to the answer; cycles per bit

static FAST void uhDrive(int lv) {
  uint32_t on = (lv & 1 ? UH_DP : 0) | (lv & 2 ? UH_DM : 0);
  REG_WRITE(GPIO_OUT_W1TC_REG, (UH_DP | UH_DM) & ~on);
  REG_WRITE(GPIO_OUT_W1TS_REG, on);
}
static FAST void uhOutput(bool on) { REG_WRITE(on ? GPIO_ENABLE_W1TS_REG : GPIO_ENABLE_W1TC_REG, UH_DP | UH_DM); }
static FAST int uhRead() {
  uint32_t v = REG_READ(GPIO_IN_REG);
  return (v & UH_DP ? 1 : 0) | (v & UH_DM ? 2 : 0);
}
static void IRAM_ATTR uhSend(const UsbLevels *L) {
  uint32_t t = cc() + 60;
  uhDrive(LV_J); uhOutput(true);
  for (int i = 0; i < L->n; i++, t += uhBit) { untilCc(t); uhDrive(L->lv[i]); }
  untilCc(t); uhOutput(false);
}
static bool IRAM_ATTR uhAnswer() {                        // record the device's packet, change by change
  uint32_t t0 = cc(), lim = 18 * uhBit;
  uhN = 0;
  while (uhRead() != LV_K) if (cc() - t0 > lim) return false;
  int last = LV_K; uhT[0] = cc(); uhL[0] = LV_K; uhN = 1;
  uhDelay = uhT[0] - t0 + uhBit;                          // our J lasted one bit before t0
  for (;;) {
    int v = uhRead();
    uint32_t now = cc();
    if (v != last) {
      uhT[uhN] = now; uhL[uhN] = v; last = v;
      if (++uhN >= 139) return true;
      // low for over one bit, then J: the end. A shorter low is only the moment between two levels
      if (v == LV_J && uhL[uhN - 2] == LV_SE0 && now - uhT[uhN - 2] > uhBit) return true;
    } else if (now - uhT[uhN - 1] > 12 * uhBit) return true;
  }
}
static FAST void uhGap() { untilCc(cc() + 3 * uhBit); }
static void IRAM_ATTR uhRun(const UsbLevels *a, const UsbLevels *b, bool ack) {
  CRIT_BEGIN();
  uhSend(a);
  if (b) { uhGap(); uhSend(b); }
  bool got = uhAnswer();
  if (got && ack && uhT[uhN - 1] - uhT[0] > 24 * uhBit) { uhGap(); uhSend(&uhAck); }    // longer than a handshake: data. Checked later
  CRIT_END();
}
static uint8_t uhPid, uhBuf[8];
static int uhRepeats;                                     // transactions that had to be repeated (a perfect bus: 0)
static int uhResult() {                                   // data bytes, or < 0 (-10 = no answer)
  if (!uhN) return -10;
  int n = up_decode(uhT, uhL, uhN, uhBit, &uhPid, uhBuf, 8);
  uint32_t tenth = uhDelay * 10 / uhBit;
  if (n >= 0 && (tenth < 20 || tenth > 75)) dlog("usbh error answer after %u.%u bits\n", (unsigned)(tenth / 10), (unsigned)(tenth % 10));
  return n;
}
static int uhIn(int addr, int ep) {                       // IN, repeated while the device says NAK
  up_token(&uhTok, U_IN, addr, ep);
  for (int bad = 0; !devStop && esp_timer_get_time() < devDeadline;) {
    uhRun(&uhTok, NULL, true);
    int n = uhResult();
    if (n >= 0 && uhPid != U_NAK) return n;
    if (n < 0) { uhRepeats++; if (++bad == 3) return n; }
    delayMicroseconds(100);
  }
  return -11;
}
static bool uhOut(int addr, uint8_t tok, uint8_t pid, const uint8_t *d, int len) {
  up_token(&uhTok, tok, addr, 0);
  up_data(&uhData, pid, d, len);
  for (int k = 0; k < 3; k++) {
    uhRun(&uhTok, &uhData, false);
    if (uhResult() == 0 && uhPid == U_ACK) return true;
    uhRepeats++;
    delayMicroseconds(200);
  }
  return false;
}
static int uhControl(int addr, const uint8_t *s, uint8_t *out, int max) {      // bytes read, or < 0
  int want = s[6] | s[7] << 8, got = 0, dup = 0; uint8_t tog = 1;
  if (!uhOut(addr, U_SETUP, U_DATA0, s, 8)) return -20;
  if (!(s[0] & 0x80)) { int n = uhIn(addr, 0); return n < 0 ? n : (uhPid == U_DATA1 && n == 0) ? 0 : -21; }
  while (got < want) {
    int n = uhIn(addr, 0);
    if (n < 0) return n;
    if (uhPid == U_STALL) return -22;
    if (uhPid != (tog ? U_DATA1 : U_DATA0)) {             // the device did not hear our ACK and sent it again: skip it
      uhRepeats++;
      if (++dup == 3) return -23;
      continue;
    }
    for (int i = 0; i < n && got < max; i++) out[got++] = uhBuf[i];
    tog ^= 1;
    if (n < 8) break;
  }
  return uhOut(addr, U_OUT, U_DATA1, NULL, 0) ? got : -24;
}
static void uhReset() {
  uhDrive(LV_SE0); uhOutput(true); idleDelay(15000);
  uhDrive(LV_J); delayMicroseconds(2); uhOutput(false); idleDelay(10000);
}
static void uhLogHex(const char *name, const uint8_t *d, int n) {
  if (n < 0) { dlog("usbh error %s %d\n", name, n); return; }
  dlog("usbh %s ", name);
  for (int i = 0; i < n; i++) dlog("%02x", d[i]);
  dlog("\n");
}
static void devUsbh() {
  static uint8_t d[64];
  int a = devI[0];
  uhRepeats = 0;
  uhBit = cpuMHz * 2 / 3;                                 // 1.5 Mbit/s
  up_hand(&uhAck, U_ACK);
  REG_SET_BIT(IO_MUX_GPIO4_REG, FUN_PD); REG_CLR_BIT(IO_MUX_GPIO4_REG, FUN_PU);        // idle J: D+ low, D- high
  REG_SET_BIT(IO_MUX_GPIO13_REG, FUN_PU); REG_CLR_BIT(IO_MUX_GPIO13_REG, FUN_PD);
  uhOutput(false);
  if (!idleDelay(200000)) return;                          // time for the host loop on the other core to start
  uhReset();
  uint8_t sa[8] = {0, 5, (uint8_t)a, 0, 0, 0, 0, 0}, gd[8] = {0x80, 6, 0, 1, 0, 0, 18, 0}, gc[8] = {0x80, 6, 0, 2, 0, 0, 255, 0},
          gq[8] = {0x80, 6, 0, 6, 0, 0, 10, 0}, sc[8] = {0, 9, 1, 0, 0, 0, 0, 0};
  int n = uhControl(0, sa, d, 64);
  if (n < 0) { dlog("usbh error setaddress %d\n", n); return; }
  idleDelay(2000);
  uhLogHex("device", d, uhControl(a, gd, d, 64));
  uhLogHex("config", d, uhControl(a, gc, d, 64));
  n = uhControl(a, gq, d, 64);
  dlog(n == -22 ? "usbh stall ok\n" : "usbh error unknown descriptor: %d, expected a STALL\n", n);
  n = uhControl(a, sc, d, 64);
  dlog(n == 0 ? "usbh setconfig ok\n" : "usbh error setconfig %d\n", n);
  for (int k = 0, tog = 0; k < devI[1]; k++, tog ^= 1) {
    n = uhIn(a, 1);
    if (n >= 0 && uhPid != (tog ? U_DATA1 : U_DATA0)) { uhRepeats++; n = uhIn(a, 1); }   // sent again: skip it
    if (n < 0) { dlog("usbh error report %d\n", n); return; }
    dlog("usbh report DATA%d ", uhPid == U_DATA1);
    for (int i = 0; i < n; i++) dlog("%02x", uhBuf[i]);
    dlog("\n");
    idleDelay(1000);
  }
  dlog("usbh repeats %d\n", uhRepeats);
}

// ---------------------------------------------------------------------
// Devices of the version 3.1 cards (37 to 40). clkWait: like waitPin, for a clock that may stand still while the PC thinks. It runs with
// interrupts off and opens them for a moment once per ms, so an edge is not missed at the 10 us half periods these cards use.
// ---------------------------------------------------------------------
static bool IRAM_ATTR clkWait(int p, int v, uint32_t toUs) {
  uint32_t t0 = cc(), ms = t0, n = 0;
  while (rd(p) != v) {
    if ((uint32_t)(cc() - ms) > usCc(1000)) {
      CRIT_END();
      if (devStop || ++n * 1000 > toUs) { CRIT_BEGIN(); return false; }
      CRIT_BEGIN();
      ms = cc();
    }
  }
  return true;
}

// ----- 37 PS/2 keyboard: DATA 25, CLK 33, both open-drain. devI[0] = half clock (us), devI[1] = commands to receive,
//       devVals = frames to send first, bit 0 = start bit. Every command is acknowledged and answered with FA. -----
static void ps2Pulse() { odLow(33); delayCc(devI[0]); odRel(33); delayCc(devI[0] / 2); }
static bool ps2Send(uint32_t f) {
  if (!idleWait(33, 1)) return false;
  for (int i = 0; i < 11; i++) { wr(25, f >> i & 1); delayCc(devI[0] / 2); ps2Pulse(); }
  odRel(25);
  return idleDelay(4 * devI[0]);
}
static void devPs2() {
  if (devNVals && !idleDelay(500)) return;               // nothing to send: listen at once
  for (int i = 0; i < devNVals; i++) if (!ps2Send(devVals[i])) return;
  if (devNVals) dlog("ps2 sent %d\n", devNVals);
  for (int c = 0; c < devI[1]; c++) {
    if (!idleWait(33, 0)) { dlog("ps2 error: no request to send\n"); return; }
    int64_t t0 = esp_timer_get_time();
    if (!idleWait(33, 1)) { dlog("ps2 error: CLK stays low\n"); return; }
    int hold = esp_timer_get_time() - t0;
    delayCc(devI[0]);
    uint32_t got = rd(25);
    for (int i = 1; i <= 10; i++) { ps2Pulse(); got |= (uint32_t)rd(25) << i; delayCc(devI[0] / 2); }
    odLow(25); delayCc(devI[0] / 4); ps2Pulse(); odRel(25);
    dlog("ps2 got %03X hold %d\n", (unsigned)got, hold);
    if (!idleDelay(4 * devI[0]) || !ps2Send(0x7F4)) return;      // FA: start 0, 8 bits, parity 1, stop 1
  }
}

// ----- 38 JTAG TAP: TCK 32, TMS 34, TDI 35, TDO out 26. devVals[0] = IDCODE. 4-bit instructions: 9 IDCODE, 2 register, others bypass -----
enum { TLR, RTI, SDR, CDR, SHD, E1D, PDR, E2D, UDR, SIR, CIR, SHI, E1I, PIR, E2I, UIR };
static DRAM_ATTR const uint8_t tapNext[16][2] = {
  {RTI, TLR}, {RTI, SDR}, {CDR, SIR}, {SHD, E1D}, {SHD, E1D}, {PDR, UDR}, {PDR, E2D}, {SHD, UDR}, {RTI, SDR},
  {CIR, TLR}, {SHI, E1I}, {SHI, E1I}, {PIR, UIR}, {PIR, E2I}, {SHI, UIR}, {RTI, SDR}};
static const char *const tapName[16] = {"TLR", "RTI", "SelDR", "CapDR", "ShDR", "Ex1DR", "PaDR", "Ex2DR", "UpDR", "SelIR", "CapIR", "ShIR", "Ex1IR", "PaIR", "Ex2IR", "UpIR"};
static void IRAM_ATTR devJtag() {
  int s = SHI, ir = 0, len = 1, clocks = 0;              // it begins somewhere: the reset must be enough
  uint32_t sh = 0, reg = 0, wrote = 0;
  if (!idleWait(32, 0)) return;
  CRIT_BEGIN();
  while (clkWait(32, 1, clocks ? 250000 : 2000000)) {
    int tms = rd(34), tdi = rd(35);
    if (s == CIR) { sh = 1; len = 4; }
    else if (s == CDR) { sh = ir == 9 ? devVals[0] : ir == 2 ? reg : 0; len = ir == 9 ? 32 : ir == 2 ? 16 : 1; }
    else if (s == SHI || s == SHD) sh = (sh >> 1) | ((uint32_t)tdi << (len - 1));
    s = tapNext[s][tms];
    if (s == TLR) ir = 9;
    clocks++;
    if (!clkWait(32, 0, 250000)) break;
    if (s == UIR) ir = sh & 15;
    else if (s == UDR && ir == 2) { reg = sh & 0xFFFF; if (reg) wrote = reg; }
    wr(26, s == SHI || s == SHD ? sh & 1 : 1);           // TDO changes after the falling edge
  }
  CRIT_END();
  dlog("jtag wrote %04X ir %X state %s clocks %d\n", (unsigned)wrote, ir, tapName[s], clocks);
}

// ----- 39 SWD debug port: SWCLK 32, SWDIO 25 (open-drain with pull-up). devVals[0] = IDCODE, devI[0] = first answer (1 OK, 2 WAIT, 4 FAULT) -----
static void IRAM_ATTR devSwd() {
  enum { OFF, RST, IDLE, REQ, ANS, WRITE, TURN } s = OFF;
  uint32_t regs[4] = {devVals[0], 0, 0, 0}, wa[8], wd[8], data = 0, outLo = 0, outHi = 0;
  int ones = 0, n = 0, nout = 0, k = 0, clocks = 0, errors = 0, nw = 0, first = devI[0], ack = 1, rdn = 0, a = 0, par = 0;
  uint32_t req = 0;
  if (!idleWait(32, 0)) return;
  CRIT_BEGIN();
  while (clkWait(32, 1, clocks ? 250000 : 2000000)) {
    int b = rd(25), drive = 1;
    clocks++;
    ones = b ? ones + 1 : 0;
    if (ones >= 50 && (s == OFF || s == IDLE)) s = RST;
    else switch (s) {
      case OFF: break;
      case RST: if (!b) s = IDLE; break;
      case IDLE: if (b) { s = REQ; req = 1; n = 1; } break;
      case REQ:
        req |= (uint32_t)b << n;
        if (++n == 8) {
          int p = (req >> 1 ^ req >> 2 ^ req >> 3 ^ req >> 4) & 1;
          if (p != (int)(req >> 5 & 1) || (req & 0x40) || !(req & 0x80)) { s = OFF; ones = 0; break; }
          rdn = req >> 2 & 1; a = req >> 3 & 3;
          ack = first; first = 1;
          uint32_t v = regs[a];
          outLo = ack | v << 3; outHi = v >> 29 | (uint32_t)(__builtin_popcount(v) & 1) << 3;
          nout = rdn && ack == 1 ? 36 : 3;
          k = 0; s = ANS;                                // this was the last bit of the request, the next clock is the turnaround
        }
        break;
      case ANS:
        if (k < nout) { drive = k < 32 ? outLo >> k & 1 : outHi >> (k - 32) & 1; k++; }
        else { s = ack == 1 && !rdn ? WRITE : TURN; n = 0; data = 0; par = 0; }
        break;
      case TURN: s = IDLE; break;
      case WRITE:                                        // turnaround, 32 bits, parity
        if (n >= 1 && n <= 32) { data |= (uint32_t)b << (n - 1); par ^= b; }
        if (n++ == 33) {
          if (par != b) errors++;
          else if (a) { regs[a] = data; if (nw < 8) { wa[nw] = a * 4; wd[nw++] = data; } }
          s = IDLE;
        }
        break;
    }
    wr(25, drive);                                       // 1 = released: the pull-up or the host
    if (!clkWait(32, 0, 250000)) break;
  }
  odRel(25);
  CRIT_END();
  for (int i = 0; i < nw; i++) dlog("swd write %X %08X\n", (unsigned)wa[i], (unsigned)wd[i]);
  dlog("swd errors %d clocks %d\n", errors, clocks);
}

// ----- 40 CAN: the bus and a second node, 125 kbit/s. Engine TXD 34, RXD out 26 = TXD AND our own bit. devBits[0] = bits to send (0 = none),
//       devI[0] = 1: start with the engine's start bit (arbitration), devI[1] = frames to receive, devI[2] = acknowledge them.
//       Same algorithm as Node in protocols/p40_can_node.py -----
static void IRAM_ATTR devCan() {
  static DRAM_ATTR uint8_t back[160], body[160];
  const uint32_t BITC = usCc(8), SMP = usCc(8) * 7 / 10;
  bool toSend = devNBits[0] > 0, sending = false, busy = false, high = false;
  int nrx = devI[1], drive = 1, k = 0, nb = 0;
  uint32_t t0 = 0, idle = cc(), ms = cc();
  int last = 0, prev = 2, run = 0, skip = 0, n = 0, total = 999, ph = 0, bad = 0, slot = 1;
  uint32_t crc = 0;
  CRIT_BEGIN();
  while (toSend || nrx > 0 || sending || busy) {
    uint32_t t = cc();
    int level = rd(34) & drive;
    if (sending) {
      if (t - t0 >= (uint32_t)(k + 1) * BITC) k++;
      if (k >= devNBits[0]) {
        drive = 1; wr(26, rd(34)); sending = toSend = false; high = false;
        CRIT_END();
        char h[48]; bitsHex(back, nb, h); dlog("can sent %d:%s\n", nb, h);
        CRIT_BEGIN(); ms = cc();
        continue;
      }
      drive = devBits[0][k];
      if (nb <= k && t - t0 >= (uint32_t)k * BITC + SMP) back[nb++] = level;
    } else if (!busy) {
      if (level) {
        if (!high) { high = true; idle = t; }
        if (toSend && !devI[0] && t - idle >= 11 * BITC) { sending = true; t0 = t; k = nb = 0; drive = devBits[0][0]; }
        else if ((uint32_t)(t - ms) > usCc(1000) && t - idle > 12 * BITC) {       // the bus is free: let the interrupts in
          CRIT_END();
          bool stop = devStop || esp_timer_get_time() > devDeadline;
          CRIT_BEGIN();
          if (stop) break;
          ms = cc();
          if (rd(34) && !toSend) idle = ms - 13 * BITC;
        }
      } else {
        high = false;
        if (toSend && devI[0]) { sending = true; t0 = t; k = nb = 0; drive = devBits[0][0]; }
        else if (nrx > 0) { busy = true; t0 = t; k = 0; last = 0; prev = 2; run = skip = n = ph = bad = 0; total = 999; crc = 0; slot = 1; }
      }
    } else {
      if (last && !level && drive) { t0 = t; k = 0; }                              // a falling edge that is not ours: the bit starts here
      last = level;
      uint32_t at = t - t0;
      if (at >= (uint32_t)k * BITC) drive = ph == 2 && devI[2] && !bad ? 0 : 1;
      if (at >= (uint32_t)k * BITC + SMP) {
        k++;
        int b = level;
        if (ph) { if (ph == 2) slot = b; else if (!b) bad = 1; ph++; }             // 1 CRC delimiter, 2 ACK slot, 3 delimiter, 4-10 end
        else {
          if (skip) { if (b == prev) bad = 2; skip = 0; run = 1; prev = b; }
          else {
            run = b == prev ? run + 1 : 1; prev = b;
            if (n < 160) body[n] = b;
            n++;
            crc = (crc << 1 & 0x7FFF) ^ (((crc >> 14) ^ b) & 1 ? 0x4599 : 0);
            skip = run == 5;
            if (n == 19) { int d = body[15] << 3 | body[16] << 2 | body[17] << 1 | body[18]; total = 34 + 8 * (d > 8 ? 8 : d); }
          }
          if (n == total && !skip) { ph = 1; bad = crc != 0; }
        }
        if (ph == 11 || bad == 2) {
          drive = 1; busy = false; high = false; nrx--;
          wr(26, rd(34));
          CRIT_END();
          int m = n > 15 ? n - 15 : 0;
          char h[48]; bitsHex(body, m, h); dlog("can heard %d:%s crc %d slot %d\n", m, h, bad ? 0 : 1, slot);
          CRIT_BEGIN(); ms = cc();
          continue;
        }
      }
    }
    wr(26, rd(34) & drive);
  }
  wr(26, 1);
  CRIT_END();
  if (toSend || nrx > 0) dlog("can timeout, %d frames missing\n", nrx + (toSend ? 1 : 0));
}

typedef void (*DevFn)();
static DevFn devFn;
static void devRunner(void *) { devFn(); devBusy = false; vTaskDelete(NULL); }

// dev <name> <timeout_ms> <args..>: set the pins, start the responder on core 0, return at once
static void cmdDev() {
  if (!needArgs(3)) return;
  if (devBusy) { err("a device is still running: devwait first"); return; }
  const char *name = tok[1];
  long ms = dec(2);
  // the responder busy-waits on core 0 and starves its idle task: stay under the 5 s task watchdog
  if (ms < 1 || ms > 4000) { err("device timeout must be 1..4000 ms"); return; }
  devNPins = 0; devNVals = 0; devNBytes = 0; devNBits[0] = devNBits[1] = 0; devLogLen = 0; devLog[0] = 0;
  int a = 3;                                             // first argument
  if (!strcmp(name, "hx711")) {
    if (!needArgs(5)) return;
    if (!needArgs(6)) return;
    devI[0] = dec(a); devI[1] = dec(a + 1);
    for (int i = a + 2; i < ntok && devNVals < 16; i++) devVals[devNVals++] = hx(i);
    devPin(35, GPIO_MODE_INPUT, 0); devPin(27, GPIO_MODE_INPUT_OUTPUT, 1);
    devFn = devHx711;
  } else if (!strcmp(name, "ow")) {
    if (!needArgs(5)) return;
    devNBits[0] = parseBits(tok[a], devBits[0], 160); devNBits[1] = parseBits(tok[a + 1], devBits[1], 160);
    if (devNBits[0] < 0 || devNBits[1] < 0) { err("bits must be <n>:<hex>"); return; }
    devPin(25, GPIO_MODE_INPUT_OUTPUT_OD, 1);
    devFn = devOw;
  } else if (!strcmp(name, "unio")) {
    if (!needArgs(6)) return;
    devI[0] = dec(a); devI[1] = hx(a + 1); devNBytes = parseBytes(tok[a + 2], devBytes, 64);
    devPin(25, GPIO_MODE_INPUT_OUTPUT_OD, 1);
    devFn = devUnio;
  } else if (!strcmp(name, "biss")) {
    if (!needArgs(5)) return;
    devI[0] = dec(a); devNBits[0] = parseBits(tok[a + 1], devBits[0], 160);
    if (devNBits[0] < 0) { err("bits must be <n>:<hex>"); return; }
    devPin(35, GPIO_MODE_INPUT, 0); devPin(27, GPIO_MODE_INPUT_OUTPUT, 1);
    devFn = devBiss;
  } else if (!strcmp(name, "sht")) {
    if (!needArgs(5)) return;
    devI[0] = dec(a);
    for (int i = a + 1; i < ntok && devNBytes < 8; i++) devBytes[devNBytes++] = hx(i);
    devPin(35, GPIO_MODE_INPUT, 0); devPin(25, GPIO_MODE_INPUT_OUTPUT_OD, 1);
    devFn = devSht;
  } else if (!strcmp(name, "pdm")) {
    if (!needArgs(4)) return;
    devNBits[0] = parseBits(tok[a], devBits[0], 160);
    if (devNBits[0] <= 0) { err("bits must be <n>:<hex>"); return; }
    devPin(35, GPIO_MODE_INPUT, 0); devPin(27, GPIO_MODE_INPUT_OUTPUT, devBits[0][0]);
    devFn = devPdm;
  } else if (!strcmp(name, "sd")) {
    devPin(34, GPIO_MODE_INPUT, 0); devPin(25, GPIO_MODE_INPUT_OUTPUT_OD, 1);
    devFn = devSd;
  } else if (!strcmp(name, "i2s")) {
    if (!needArgs(4)) return;
    devI[0] = dec(a);
    devPin(34, GPIO_MODE_INPUT, 0); devPin(35, GPIO_MODE_INPUT, 0); devPin(32, GPIO_MODE_INPUT, 0);
    devFn = devI2s;
  } else if (!strcmp(name, "cam")) {
    if (!needArgs(8)) return;
    devI[0] = dec(a); devI[1] = dec(a + 1); devI[2] = dec(a + 2); devI[3] = dec(a + 3);
    devNBytes = parseBytes(tok[a + 4], devBytes, 64);
    for (int i = 0; i < 8; i++) devPin(CAM_D[i], GPIO_MODE_INPUT_OUTPUT, 1);
    devPin(26, GPIO_MODE_INPUT_OUTPUT, 0); devPin(27, GPIO_MODE_INPUT_OUTPUT, 0); devPin(22, GPIO_MODE_INPUT_OUTPUT, 0);
    devFn = devCam;
  } else if (!strcmp(name, "i3c")) {
    devPin(25, GPIO_MODE_INPUT_OUTPUT_OD, 1); devPin(33, GPIO_MODE_INPUT_OUTPUT_OD, 1);
    devFn = devI3c;
  } else if (!strcmp(name, "spis")) {
    if (!needArgs(5)) return;
    devI[0] = dec(a); devNBits[0] = parseBits(tok[a + 1], devBits[0], 160);
    if (devI[0] < 0 || devI[0] > 3 || devNBits[0] < 1) { err("spis <ms> <mode 0-3> <n>:<hex>"); return; }
    devPin(34, GPIO_MODE_INPUT, 0); devPin(35, GPIO_MODE_INPUT, 0); devPin(32, GPIO_MODE_INPUT, 0);
    devPin(27, GPIO_MODE_INPUT_OUTPUT, 0);
    devFn = devSpis;
  } else if (!strcmp(name, "spim")) {
    if (!needArgs(6)) return;
    devI[0] = dec(a); devI[1] = dec(a + 1); devNBits[0] = parseBits(tok[a + 2], devBits[0], 160);
    if (devI[0] < 0 || devI[0] > 3 || devI[1] < 1 || devI[1] > 100 || devNBits[0] < 1) {
      err("spim <ms> <mode 0-3> <half_us 1-100> <n>:<hex>"); return;
    }
    devPin(22, GPIO_MODE_INPUT_OUTPUT, 1);               // not selected before SCK and MOSI are touched
    devPin(26, GPIO_MODE_INPUT_OUTPUT, devI[0] >> 1); devPin(27, GPIO_MODE_INPUT_OUTPUT, 0);
    devPin(34, GPIO_MODE_INPUT, 0);
    devFn = devSpim;
  } else if (!strcmp(name, "i2c")) {
    if (!needArgs(6)) return;
    devI[0] = hx(a); devI[1] = dec(a + 1); devI[2] = dec(a + 2);
    if (devI[1] < 0 || devI[1] > 1000) { err("i2c stretch must be 0..1000 us"); return; }
    devPin(25, GPIO_MODE_INPUT_OUTPUT_OD, 1); devPin(33, GPIO_MODE_INPUT_OUTPUT_OD, 1);
    devFn = devI2c;
  } else if (!strcmp(name, "usbh")) {
    if (!needArgs(5)) return;
    devI[0] = dec(a); devI[1] = dec(a + 1);
    if (devI[0] < 1 || devI[0] > 127 || devI[1] < 0 || devI[1] > 32) { err("usbh <ms> <addr 1-127> <reports 0-32>"); return; }
    cpuMHz = getCpuFrequencyMhz();
    devPin(4, GPIO_MODE_INPUT, 0); devPin(13, GPIO_MODE_INPUT, 0);
    devFn = devUsbh;
  } else if (!strcmp(name, "ps2")) {
    if (!needArgs(5)) return;
    devI[0] = dec(a); devI[1] = dec(a + 1);
    if (devI[0] < 20 || devI[0] > 100) { err("ps2 <ms> <half_us 20-100> <commands> <frames..>"); return; }
    for (int i = a + 2; i < ntok && devNVals < 16; i++) devVals[devNVals++] = hx(i);
    devPin(25, GPIO_MODE_INPUT_OUTPUT_OD, 1); devPin(33, GPIO_MODE_INPUT_OUTPUT_OD, 1);
    devFn = devPs2;
  } else if (!strcmp(name, "jtag")) {
    if (!needArgs(4)) return;
    devVals[0] = hx(a);
    devPin(32, GPIO_MODE_INPUT, 0); devPin(34, GPIO_MODE_INPUT, 0); devPin(35, GPIO_MODE_INPUT, 0);
    devPin(26, GPIO_MODE_INPUT_OUTPUT, 1);
    devFn = devJtag;
  } else if (!strcmp(name, "swd")) {
    if (!needArgs(5)) return;
    devVals[0] = hx(a); devI[0] = dec(a + 1);
    if (devI[0] != 1 && devI[0] != 2 && devI[0] != 4) { err("swd <ms> <idcode> <first answer 1, 2 or 4>"); return; }
    devPin(32, GPIO_MODE_INPUT, 0); devPin(25, GPIO_MODE_INPUT_OUTPUT_OD, 1);
    devFn = devSwd;
  } else if (!strcmp(name, "can")) {
    if (!needArgs(7)) return;
    devNBits[0] = !strcmp(tok[a], "-") ? 0 : parseBits(tok[a], devBits[0], 160);
    devI[0] = dec(a + 1); devI[1] = dec(a + 2); devI[2] = dec(a + 3);
    if (devNBits[0] < 0) { err("can <ms> <bits or -> <join 0/1> <frames to receive> <ack 0/1>"); return; }
    devPin(34, GPIO_MODE_INPUT, 0); devPin(26, GPIO_MODE_INPUT_OUTPUT, 1);
    devFn = devCan;
  } else { err("device must be hx711, ow, unio, biss, sht, pdm, sd, i2s, i3c, spis, spim, i2c, usbh, cam, ps2, jtag, swd or can"); return; }
  devStop = false;
  devDeadline = esp_timer_get_time() + (int64_t)ms * 1000;
  devBusy = true;
  if (xTaskCreatePinnedToCore(devRunner, "dev", 6144, NULL, 5, NULL, 0) != pdPASS) {
    devBusy = false; devPinsRelease(); err("task start failed"); return;
  }
  ok();
}

// devwait <ms>: wait for the responder to finish (or stop it), print its log, release its pins
static void cmdDevwait() {
  if (!needArgs(2)) return;
  uint32_t t0 = millis(), ms = dec(1);
  while (devBusy && millis() - t0 < ms) delay(1);
  if (devBusy) { devStop = true; t0 = millis(); while (devBusy && millis() - t0 < 1000) delay(1); }
  if (devBusy) { err("device did not stop"); return; }
  devPinsRelease();
  char *p = devLog;
  while (*p) {
    char *e = strchr(p, '\n');
    if (e) *e = 0;
    Serial.print("dev "); Serial.println(p);
    if (!e) break;
    p = e + 1;
  }
  ok();
}

// ---------------------------------------------------------------------
// usb <ms> <4 program addresses> [buttons,x,y ..]: the host side of the USB mouse (card 25). The engine answers the
// PC; this loop supplies descriptors and reports through usb_mouse.h. SPI runs at 4 MHz here: between two control
// transfers the PC leaves little time to empty the receive queue.
// ---------------------------------------------------------------------
#include "usb_mouse.h"

static void usbFlushOut() {
  uint8_t r[8];
  for (int i = 0; i < usbOutLen; i += 1 + usbOut[i]) xfer(usbOut + i + 1, r, usbOut[i]);
  usbOutLen = 0;
}
static int readFast(uint8_t sm, uint16_t *w, int max) {   // command 0B: all waiting words in one transaction
  int n = 0;
  SPI.beginTransaction(SPISettings(spiHz, MSBFIRST, SPI_MODE0));
  digitalWrite(PIN_CS, LOW);
  delayMicroseconds(1);
  SPI.transfer(0x0B); SPI.transfer(sm);
  while ((SPI.transfer(0) & rxDataBit(sm)) && n < max) {
    uint8_t hi = SPI.transfer(0);
    w[n++] = hi << 8 | SPI.transfer(0);
  }
  delayMicroseconds(1);
  digitalWrite(PIN_CS, HIGH);
  SPI.endTransaction();
  return n;
}
static void cmdUsb() {
  if (!needArgs(6)) return;
  uint32_t ms = dec(1), t0 = millis(), tMove = t0, tLog = t0, keepHz = spiHz;
  uint32_t seen = 0xFFFFFFFF;
  int nmv = ntok - 6, mv = 0;
  uint16_t w[16];
  uint8_t t[2] = {0x0A, 0}, r[2];
  spiHz = 4000000;
  xfer(t, r, 2);
  // Version 2.x or 3.x. 00 = version 1 or no answer, FF = MISO not connected
  if ((r[1] >> 4) != 2 && (r[1] >> 4) != 3) { spiHz = keepHz; err("the engine does not answer as version 2 or 3 at 4 MHz SPI"); return; }
  usb_start(dec(2), dec(3), dec(4), dec(5));
  while (millis() - t0 < ms && !Serial.available()) {     // any key stops it
    for (int sm = 0; sm < 2; sm++) {
      usbFlushOut();                                      // before every read (see usb_mouse.h)
      usb_poll(sm, w, readFast(sm, w, 16));
    }
    if (nmv > 0) {
      int b, x, y;
      if (mv < nmv && sscanf(tok[6 + mv], "%d,%d,%d", &b, &x, &y) == 3 && usb_move(x, y, b)) mv++;
      if (mv == nmv && (int)U.reports >= nmv) break;      // everything was sent and acknowledged
    } else if (millis() - tMove >= 10) {                  // a circle, about 3 s around
      static float a = 0;
      tMove = millis();
      if (usb_move((int8_t)lroundf(6 * cosf(a)), (int8_t)lroundf(6 * sinf(a)), 0)) a += 0.02f;
    }
    uint32_t sum = U.resets + U.setups + U.config;
    if (nmv <= 0 && sum != seen && millis() - tLog > 500) {
      seen = sum; tLog = millis();
      Serial.printf("usb resets %u setups %u address %u config %u\n", (unsigned)U.resets, (unsigned)U.setups, U.addr, U.config);
    }
  }
  spiHz = keepHz;
  Serial.printf("usb done resets %u setups %u stalls %u address %u config %u reports %u resent %u\n", (unsigned)U.resets,
                (unsigned)U.setups, (unsigned)U.stalls, U.addr, U.config, (unsigned)U.reports, (unsigned)U.resent);
  ok();
}

void cmd() {
  split();
  if (ntok == 0) return;
  const char *c = tok[0];

  if (!strcmp(c, "ping")) { Serial.println("pio_bridge 2"); ok(); }   // 2 = numbered commands (see numbered())
  else if (!strcmp(c, "help")) { help(); ok(); }

  else if (!strcmp(c, "x")) {
    if (!needArgs(2)) return;
    uint8_t t[64], r[64]; int n = min(ntok - 1, 64);
    for (int i = 0; i < n; i++) t[i] = hx(i + 1);
    xfer(t, r, n);
    Serial.print("reply");
    for (int i = 0; i < n; i++) Serial.printf(" %02X", r[i]);
    Serial.println(); ok();
  }
  else if (!strcmp(c, "load")) {
    if (!needArgs(3)) return;
    int a = dec(1);
    for (int i = 2; i < ntok; i++) writeInstr(a + i - 2, hx(i));
    ok();
  }
  else if (!strcmp(c, "set")) {
    if (!needArgs(4)) return;
    setting(dec(1), dec(2), hx(3)); ok();
  }
  else if (!strcmp(c, "run")) {
    if (!needArgs(2)) return;
    runMask(hx(1)); ok();
  }
  else if (!strcmp(c, "push")) {
    if (!needArgs(3)) return;
    int sm = dec(1);
    for (int i = 2; i < ntok; i++) {
      uint32_t t0 = millis();
      while (status() & txFullBit(sm)) {
        if (millis() - t0 > 1000) { Serial.printf("pushed %d\n", i - 2); err("TX queue stayed full"); return; }
      }
      pushWord(sm, hx(i));
    }
    ok();
  }
  else if (!strcmp(c, "rp")) {               // run, then push at once (no USB delay in between)
    if (!needArgs(4)) return;
    runMask(hx(1));
    int sm = dec(2);
    for (int i = 3; i < ntok; i++) {
      uint32_t t0 = millis();
      while (status() & txFullBit(sm)) {
        if (millis() - t0 > 1000) { err("TX queue stayed full"); return; }
      }
      pushWord(sm, hx(i));
    }
    ok();
  }
  else if (!strcmp(c, "pushf") || !strcmp(c, "rpf")) {   // fast push with command 0C (see pushFast)
    bool withRun = (c[0] == 'r');
    int a = withRun ? 2 : 1;                     // index of <sm>
    if (!needArgs(a + 2)) return;
    static uint16_t fw[200];
    int n = ntok - a - 1;
    for (int k = 0; k < n; k++) fw[k] = hx(a + 1 + k);
    if (versionFast() < 0x21) { err("fast push needs engine v2.1 (version 21) at 4 MHz SPI"); return; }
    if (withRun) runMask(hx(1));
    int got = pushFast(dec(a), fw, n, 1000);
    if (got < n) { Serial.printf("pushed %d\n", got); err("TX queue stayed full"); return; }
    ok();
  }
  else if (!strcmp(c, "read")) {
    if (!needArgs(4)) return;
    int sm = dec(1), n = dec(2); uint32_t ms = dec(3);
    Serial.print("data");
    int got = 0; uint32_t t0 = millis();
    while (got < n && millis() - t0 < ms) {
      if (status() & rxDataBit(sm)) { Serial.printf(" %04X", readWord(sm)); got++; }
    }
    Serial.println(); ok();
  }
  else if (!strcmp(c, "stream")) {           // push words and read results at the same time
    if (!needArgs(4)) return;
    int sm = dec(1), nread = dec(2), nw = ntok - 4, i = 0, got = 0;
    uint32_t ms = dec(3), t0 = millis();
    static uint16_t sbuf[128];
    if (nread > 128) nread = 128;
    while ((i < nw || got < nread) && millis() - t0 < ms) {
      uint8_t st = status();
      if ((st & rxDataBit(sm)) && got < nread) sbuf[got++] = readWord(sm);      // reading first: never stall the SM
      else if (i < nw && !(st & txFullBit(sm))) { pushWord(sm, hx(4 + i)); i++; }
    }
    Serial.print("data");
    for (int k = 0; k < got; k++) Serial.printf(" %04X", sbuf[k]);
    Serial.println();
    if (i < nw) { err("TX queue stayed full"); return; }
    ok();
  }
  else if (!strcmp(c, "usb")) cmdUsb();
  else if (!strcmp(c, "dev")) cmdDev();
  else if (!strcmp(c, "devwait")) cmdDevwait();
  else if (!strcmp(c, "attn")) {             // V3: wait for the attention level on MISO
    if (!needArgs(2)) return;
    Serial.printf("attn %d\n", waitAttention(dec(1)) ? 1 : 0); ok();
  }
  else if (!strcmp(c, "drain")) {            // V3: read a queue in the firmware, report once
    if (!needArgs(4)) return;
    static uint16_t dw[200];
    int most = dec(2) > 200 ? 200 : dec(2);
    uint32_t served, t0 = micros();
    int n = drain(dec(1), dw, most, dec(3), &served);
    uint32_t us = micros() - t0;
    Serial.print("data");
    for (int i = 0; i < n; i++) Serial.printf(" %04X", dw[i]);
    Serial.printf("\ndrained %d words, %u transactions, %u us\n", n, (unsigned)served, (unsigned)us); ok();
  }
  else if (!strcmp(c, "status")) { Serial.printf("status %02X\n", status()); ok(); }
  else if (!strcmp(c, "clrirq")) { if (!needArgs(2)) return; clearIrq(hx(1)); ok(); }
  else if (!strcmp(c, "spihz")) { if (!needArgs(2)) return; spiHz = dec(1); ok(); }

  else if (!strcmp(c, "pulses")) {
    if (!needArgs(4)) return;
    int pin = dec(1), level = dec(2);
    symCount = 0; halfUsed = false;
    for (int i = 3; i < ntok; i++) {
      uint32_t ticks = (uint32_t)(atof(tok[i]) * 10.0 + 0.5);
      if (!addLevel(level, ticks)) { err("too many pulses"); return; }
      level ^= 1;
    }
    if (halfUsed) symCount++;
    int idle = level;                 // the line stays at the level after the last pulse
    if (pinMode_[pin] != PM_RMT_TX) {
      releasePin(pin);
      if (!rmtInit(pin, RMT_TX_MODE, RMT_MEM_NUM_BLOCKS_1, RMT_HZ)) { err("rmtInit tx failed"); return; }
      pinMode_[pin] = PM_RMT_TX;
    }
    rmtSetEOT(pin, idle);
    if (!rmtWrite(pin, sym, symCount, 5000)) { err("rmtWrite failed"); return; }
    ok();
  }
  else if (!strcmp(c, "cap")) {
    if (!needArgs(3)) return;
    int pin = dec(1); long idleUs = dec(2);
    if (idleUs > 6500) idleUs = 6500;
    if (pinMode_[pin] != PM_RMT_RX) {
      releasePin(pin);
      if (!rmtInit(pin, RMT_RX_MODE, RMT_MEM_NUM_BLOCKS_4, RMT_HZ)) { err("rmtInit rx failed"); return; }
      pinMode_[pin] = PM_RMT_RX;
    }
    rmtSetRxMaxThreshold(pin, (uint16_t)(idleUs * 10));
    capCount = MAX_SYM;
    capPin = pin;
    if (!rmtReadAsync(pin, sym, &capCount)) { err("rmtReadAsync failed"); return; }
    ok();
  }
  else if (!strcmp(c, "capget")) {
    if (!needArgs(2)) return;
    if (capPin < 0) { err("no capture armed"); return; }
    uint32_t t0 = millis();
    while (!rmtReceiveCompleted(capPin)) {
      if (millis() - t0 > (uint32_t)dec(1)) { err("capture timeout (nothing seen)"); return; }
    }
    Serial.print("cap");
    for (size_t i = 0; i < capCount; i++) {
      if (sym[i].duration0) Serial.printf(" %d:%.1f", sym[i].level0, sym[i].duration0 / 10.0);
      if (sym[i].duration1) Serial.printf(" %d:%.1f", sym[i].level1, sym[i].duration1 / 10.0);
    }
    Serial.println(); ok();
  }
  else if (!strcmp(c, "gpio")) {
    if (!needArgs(3)) return;
    int pin = dec(1); const char *m = tok[2];
    if (pinMode_[pin] != PM_GPIO) { releasePin(pin); pinMode_[pin] = PM_GPIO; }
    if (!strcmp(m, "0") || !strcmp(m, "1")) { pinMode(pin, OUTPUT); digitalWrite(pin, m[0] == '1'); }
    else if (!strcmp(m, "od0") || !strcmp(m, "od1")) { pinMode(pin, OUTPUT_OPEN_DRAIN); digitalWrite(pin, m[2] == '1'); }
    else if (!strcmp(m, "in")) { pinMode(pin, INPUT); Serial.printf("level %d\n", digitalRead(pin)); }
    else { err("mode must be 0, 1, od0, od1 or in"); return; }
    ok();
  }
  else if (!strcmp(c, "quad")) {
    if (!needArgs(3)) return;
    const char *s = tok[1]; long step = dec(2);
    for (int p : {26, 27}) { if (pinMode_[p] != PM_GPIO) { releasePin(p); pinMode_[p] = PM_GPIO; } pinMode(p, OUTPUT); }
    // A and B must change in the SAME instant: two digitalWrite calls leave a gap that the engine
    // (sampling every ~120 ns) sees as an extra state. One store to the GPIO output register sets both.
    const uint32_t m = (1u << 26) | (1u << 27);
    for (const char *q = s; *q; q++) {
      uint32_t v = *q - '0';
      if (v > 3) { err("states must be digits 0-3"); return; }
      REG_WRITE(GPIO_OUT_REG, (REG_READ(GPIO_OUT_REG) & ~m) | ((v & 1u) << 26) | (((v >> 1) & 1u) << 27));
      delayMicroseconds(step);
    }
    ok();
  }
  else err("unknown command, type help");
}

void setup() {
  Serial.setRxBufferSize(2048);               // the default of 256 is shorter than our longest lines
  Serial.begin(115200);
  pinMode(PIN_CS, OUTPUT);
  digitalWrite(PIN_CS, HIGH);
  SPI.begin(PIN_SCK, PIN_MISO, PIN_MOSI, PIN_CS);
  for (int i = 0; i < 40; i++) pinMode_[i] = PM_NONE;
  cpuMHz = getCpuFrequencyMhz();
  delay(300);
  Serial.println("\npio_bridge ready. Type help.");
}

// Numbered commands: "#<number> <CRC-16 of 'number command'> <command>", both in hex. Now and then a whole line from the PC never
// arrives (22 Dec 2026, about 1 in 5000). With the number the PC can ask what arrived and send a lost line again, and no command
// ever runs twice.   "got n" = it runs now   "again" = damaged, send it again   "done n" = it had already run
// "#?" answers "last <number> rx <characters received>". Lines without # work as before, for the Serial Monitor.
static long lastNo = -1;
static uint32_t rxChars = 0;
static uint16_t crc16(const char *p) {
  uint16_t c = 0xFFFF;
  for (; *p; p++) {
    c ^= (uint16_t)(uint8_t)*p << 8;
    for (int i = 0; i < 8; i++) c = (c & 0x8000) ? (c << 1) ^ 0x1021 : c << 1;
  }
  return c;
}
static bool numbered() {                      // true: line now holds a plain command that must run
  if (line[0] != '#') {                       // after the first numbered command this must be a line that lost its '#'
    if (lastNo < 0 || !strcmp(line, "ping") || !strcmp(line, "help")) return true;
    Serial.println("again");
    return false;
  }
  if (line[1] == '?') { Serial.printf("last %lX rx %lu\n", lastNo, (unsigned long)rxChars); return false; }
  char *e, *f;
  long no = strtol(line + 1, &e, 16);
  if (*e != ' ') { Serial.println("again"); return false; }
  long crc = strtol(e + 1, &f, 16);
  if (*f != ' ') { Serial.println("again"); return false; }
  static char check[sizeof(line) + 8];
  snprintf(check, sizeof(check), "%lX%s", no, f);
  if (crc16(check) != crc) { Serial.println("again"); return false; }
  if (no == lastNo) { Serial.printf("done %lX\n", no); return false; }
  lastNo = no;
  Serial.printf("got %lX\n", no);
  memmove(line, f + 1, strlen(f + 1) + 1);
  return true;
}

void loop() {
  static int len = 0;
  while (Serial.available()) {
    char ch = Serial.read();
    rxChars++;
    if (ch == '\n' || ch == '\r') {
      if (len) { line[len] = 0; if (numbered()) cmd(); len = 0; }
    } else if (len < (int)sizeof(line) - 1) {
      line[len++] = ch;
    }
  }
}
