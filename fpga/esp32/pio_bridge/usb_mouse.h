// usb_mouse.h: the ESP32's half of the USB low-speed device (card 25): a boot-protocol mouse.
//
// The engine does everything with a deadline: clock recovery, NRZI, bit stuffing, CRC, address match, ACK and NAK.
// This file only decides WHAT to answer: descriptors, the address and mouse reports. While it thinks, the engine
// answers NAK ("not ready"), so nothing here is time critical except a new address (2 ms).
//
// It is plain C without any ESP32 call: the simulation compiles this same file and runs it against the RTL.
//   usb_start(...)            after the programs are loaded and running
//   usb_poll(sm, words, n)    after EVERY read of receive queue sm, also when it was empty (n = 0)
//                             Send usbOut before each read: a result from before a reset must never be read after it
//   usb_move(dx, dy, buttons) ask for one mouse report; false = the previous one is still waiting
//   usbOut / usbOutLen        SPI transactions to send now: [length, bytes...], then set usbOutLen = 0
//
// Words from SM0 (receiver), one packet:  DATA PID word (C380 or 4B80), then words with a marker bit:
//   bit 0 = 1: 15 more bits (bits 1..15, first received in bit 1)
//   bit 0 = 0: the last bits, above the lowest 1. Then, only if the CRC was right, the token (2D80 SETUP, E180 OUT).
//   0000 = both lines low. Several in one read = bus reset, a single one = the end of somebody's packet.
//   A broken packet just stops, and the next one starts with its PID word again.
//   IRQ flag 0 is set with the PID word. SM0 ignores new packets until we clear it: without that, the PC's
//   repeated tries would refill the queue faster than a slow host can empty it.
// Words from SM1 (transmitter), after each packet it sent:  D280 = the PC acknowledged it, 6980 = noise (ignore),
//   anything else = no ACK: the same packet must be given again.
// Words to SM1, one packet:  number of bytes + 1 (0 = handshake only), SYNC and PID, data bytes in pairs.

#include <stdint.h>
#include <string.h>
#include <stdbool.h>

enum { W_SETUP = 0x2D80, W_OUT = 0xE180, W_DATA0 = 0xC380, W_DATA1 = 0x4B80, W_ACK = 0xD280, W_STALL = 0x1E80, W_IN = 0x6980 };
enum { NO_TOKEN = 0xFFFF };
enum { SLOT_FREE, SLOT_EP0, SLOT_EP1, SLOT_STALL };

static const uint8_t D_DEVICE[18] = {18, 1, 0x10, 0x01, 0, 0, 0, 8, 0x09, 0x12, 0x01, 0x00, 0x00, 0x01, 1, 2, 0, 1};
static const uint8_t D_REPORT[50] = {
  0x05, 0x01, 0x09, 0x02, 0xA1, 0x01, 0x09, 0x01, 0xA1, 0x00, 0x05, 0x09, 0x19, 0x01, 0x29, 0x03, 0x15, 0x00, 0x25, 0x01,
  0x95, 0x03, 0x75, 0x01, 0x81, 0x02, 0x95, 0x01, 0x75, 0x05, 0x81, 0x01, 0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x15, 0x81,
  0x25, 0x7F, 0x75, 0x08, 0x95, 0x02, 0x81, 0x06, 0xC0, 0xC0};
static const uint8_t D_CONFIG[34] = {
  9, 2, 34, 0, 1, 1, 0, 0x80, 50,                   // one interface, bus powered, 100 mA
  9, 4, 0, 0, 1, 3, 1, 2, 0,                        // HID, boot interface, mouse
  9, 0x21, 0x10, 0x01, 0, 1, 0x22, sizeof(D_REPORT), 0,
  7, 5, 0x81, 3, 8, 0, 10};                         // endpoint 1 IN, interrupt, 8 bytes, every 10 ms
static const char *const D_STRING[3] = {NULL, "PIO engine", "Protocol emulator mouse"};

static uint8_t usbOut[1024];
static int usbOutLen;

static struct {
  uint8_t patchTok, patchEp0, patchEp1, patchArmed;  // program addresses (64.. = SM0, 128.. = SM1) of the token constants
  uint8_t addr, newAddr, config, idle, protocol;
  bool setAddr, resetSeen, flag;                     // flag: IRQ flag 0 must be cleared
  // receiver
  uint8_t st, bits[13]; int nbits; uint16_t pid;     // st: 0 wait for a PID word, 1 data, 2 verdict
  // the packet given to SM1
  uint8_t slot, data[8], n; uint16_t txPid;
  // control transfer on endpoint 0
  uint8_t ctl[64]; int ctlLen, ctlPos; bool ctlIn, ctlZlp, stall; uint8_t tog0;
  int outLeft;
  // mouse
  uint8_t rep[3]; bool repWaiting; uint8_t tog1;
  // counters for the log
  uint32_t resets, setups, stalls, acked, resent, reports;
} U;

static void usb_spi(const uint8_t *b, int n) {
  if (usbOutLen + n + 1 > (int)sizeof(usbOut)) return;
  usbOut[usbOutLen++] = (uint8_t)n;
  memcpy(usbOut + usbOutLen, b, n);
  usbOutLen += n;
}
static void usb_patch(uint8_t a, uint16_t v) { uint8_t t[4] = {0x01, a, (uint8_t)(v >> 8), (uint8_t)v}; usb_spi(t, 4); }
static void usb_push(uint16_t v) { uint8_t t[4] = {0x04, 1, (uint8_t)(v >> 8), (uint8_t)v}; usb_spi(t, 4); }

// The 16 bits after a token's PID, as the engine sees them: 7 address bits, 4 endpoint bits, CRC5
static uint16_t usb_token(uint8_t addr, uint8_t ep) {
  uint16_t v = (uint16_t)(addr | ep << 7);
  uint8_t c = 0x1F;
  for (int i = 0; i < 11; i++) {
    uint8_t top = (c >> 4 & 1) ^ (v >> i & 1);
    c = (uint8_t)((c << 1 & 0x1F) ^ (top ? 0x05 : 0));
  }
  c ^= 0x1F;
  for (int i = 0; i < 5; i++) v |= (uint16_t)((c >> (4 - i) & 1) << (11 + i));
  return v;
}

static void usb_address(uint8_t a) {
  U.addr = a;
  usb_patch(U.patchTok, usb_token(a, 0));
  usb_patch(U.patchEp0, usb_token(a, 0));
  usb_patch(U.patchEp1, U.config ? usb_token(a, 1) : NO_TOKEN);
}

static void usb_give(void) {                         // hand the packet to SM1, and only then arm its token
  usb_patch(U.patchArmed, NO_TOKEN);
  usb_push(U.slot == SLOT_STALL ? 0 : U.n + 1);
  usb_push(U.txPid);
  for (int i = 0; i < U.n; i += 2) usb_push((uint16_t)(U.data[i] | (i + 1 < U.n ? U.data[i + 1] << 8 : 0)));
  usb_patch(U.patchArmed, usb_token(U.addr, U.slot == SLOT_EP1 ? 1 : 0));
}

static void usb_next(void) {                         // anything to send? endpoint 0 first
  if (U.slot != SLOT_FREE) return;
  U.n = 0;
  if (U.stall) {
    U.stall = false; U.slot = SLOT_STALL; U.txPid = W_STALL; U.stalls++;
  } else if (U.ctlIn) {
    U.slot = SLOT_EP0;
    U.txPid = U.tog0 ? W_DATA1 : W_DATA0;
    while (U.n < 8 && U.ctlPos < U.ctlLen) U.data[U.n++] = U.ctl[U.ctlPos++];
    if (U.ctlPos >= U.ctlLen && !(U.ctlZlp && U.n == 8)) U.ctlIn = false;      // a short packet ends the transfer
  } else if (U.repWaiting && U.config) {
    U.slot = SLOT_EP1;
    U.txPid = U.tog1 ? W_DATA1 : W_DATA0;
    memcpy(U.data, U.rep, 3); U.n = 3; U.repWaiting = false;
  } else return;
  usb_give();
}

static void usb_flush(void) {                        // take back a packet that the PC does not want any more
  if (U.slot == SLOT_EP1) U.repWaiting = true;
  if (U.slot != SLOT_FREE) {
    usb_patch(U.patchArmed, NO_TOKEN);
    uint8_t t[2] = {0x09, 0x08};                     // empty SM1's queues. It runs on: a restart could cut off a NAK
    usb_spi(t, 2);
  }
  U.slot = SLOT_FREE;
}

static void usb_bus_reset(void) {
  usb_flush();
  U.config = 0; U.setAddr = U.ctlIn = U.stall = U.repWaiting = false; U.outLeft = 0;
  U.protocol = 1; U.idle = 0;
  usb_address(0);
  U.resets++;
}

static void usb_reply(const void *p, int n, int wLength) {
  if (n > (int)sizeof(U.ctl)) n = sizeof(U.ctl);
  U.ctlZlp = n < wLength && n > 0 && n % 8 == 0;
  if (n > wLength) n = wLength;
  memcpy(U.ctl, p, n);
  U.ctlLen = n; U.ctlPos = 0; U.ctlIn = true; U.tog0 = 1;
}

static void usb_setup(const uint8_t *s) {
  int wLength = s[6] | s[7] << 8;
  uint8_t b[2] = {0, 0};
  U.setups++;
  usb_flush();
  U.ctlIn = U.stall = U.setAddr = false;
  U.outLeft = 0;
  switch (s[0] << 8 | s[1]) {
    case 0x8006: case 0x8106:                        // GET_DESCRIPTOR
      if (s[3] == 1) usb_reply(D_DEVICE, sizeof(D_DEVICE), wLength);
      else if (s[3] == 2) usb_reply(D_CONFIG, sizeof(D_CONFIG), wLength);
      else if (s[3] == 0x21) usb_reply(D_CONFIG + 18, 9, wLength);
      else if (s[3] == 0x22) usb_reply(D_REPORT, sizeof(D_REPORT), wLength);
      else if (s[3] == 3 && s[2] < 3) {
        uint8_t d[64] = {4, 3, 0x09, 0x04};
        if (s[2]) {
          int n = (int)strlen(D_STRING[s[2]]);
          d[0] = (uint8_t)(2 + 2 * n);
          for (int i = 0; i < n; i++) { d[2 + 2 * i] = (uint8_t)D_STRING[s[2]][i]; d[3 + 2 * i] = 0; }
        }
        usb_reply(d, d[0], wLength);
      } else U.stall = true;
      break;
    case 0x0005: U.newAddr = s[2] & 0x7F; U.setAddr = true; usb_reply(b, 0, 0); break;
    case 0x0009: U.config = s[2]; U.tog1 = 0; usb_address(U.addr); usb_reply(b, 0, 0); break;
    case 0x8008: b[0] = U.config; usb_reply(b, 1, wLength); break;
    case 0x8000: case 0x8100: case 0x8200: usb_reply(b, 2, wLength); break;     // GET_STATUS
    case 0x0201: U.tog1 = 0; usb_reply(b, 0, 0); break;                         // CLEAR_FEATURE(endpoint)
    case 0x010B: usb_reply(b, 0, 0); break;                                     // SET_INTERFACE
    case 0x210A: U.idle = s[3]; usb_reply(b, 0, 0); break;                      // HID: SET_IDLE
    case 0x210B: U.protocol = s[2]; usb_reply(b, 0, 0); break;                  // HID: SET_PROTOCOL
    case 0xA103: b[0] = U.protocol; usb_reply(b, 1, wLength); break;
    case 0xA102: b[0] = U.idle; usb_reply(b, 1, wLength); break;
    case 0xA101: usb_reply(U.rep, 3, wLength); break;                           // HID: GET_REPORT
    default:
      if (!(s[0] & 0x80) && wLength) U.outLeft = wLength;                       // unknown write: take the data, then STALL
      else U.stall = true;
  }
  usb_next();
}

static void usb_packet(uint16_t token) {
  int n = (U.nbits - 16) / 8;
  if (U.nbits < 16 || U.nbits % 8) return;
  if (token == W_SETUP) { if (n == 8) usb_setup(U.bits); return; }
  if (U.outLeft > 0) {                               // data stage of a write this device does not know
    U.outLeft -= n;
    if (n < 8 || U.outLeft <= 0) { U.outLeft = 0; U.stall = true; usb_next(); }
  }                                                  // otherwise: the empty OUT packet that ends a read
}

static void usb_bits(uint16_t v, int n) {            // n bits, the first one in bit 0
  for (int i = 0; i < n && U.nbits < (int)sizeof(U.bits) * 8; i++, U.nbits++) {
    if (U.nbits % 8 == 0) U.bits[U.nbits / 8] = 0;
    U.bits[U.nbits / 8] |= (uint8_t)((v >> i & 1) << U.nbits % 8);
  }
}

static void usb_free(void) { uint8_t t[2] = {0x07, 0x01}; U.flag = false; usb_spi(t, 2); }      // SM0 may take the next packet

static void usb_rx0(uint16_t w) {
  if (w == 0) return;
  U.flag = true;
  if (w == W_DATA0 || w == W_DATA1) {                // never a possible last word for 0..8 bytes, so always a new packet
    U.st = 1; U.nbits = 0; U.pid = w;
  } else if (U.st == 1) {
    int low = 0;
    while (!(w >> low & 1)) low++;
    usb_bits((uint16_t)(w >> (low + 1)), 15 - low);
    if (low) U.st = 2;
  } else if (U.st == 2) {
    U.st = 0;
    if (w == W_SETUP || w == W_OUT) { usb_free(); usb_packet(w); }
  }
}

static void usb_rx1(uint16_t w) {
  if (w == W_IN || U.slot == SLOT_FREE) return;
  if (U.slot == SLOT_STALL) { U.slot = SLOT_FREE; usb_patch(U.patchArmed, NO_TOKEN); usb_next(); return; }   // nobody acknowledges a STALL
  if (w != W_ACK) { U.resent++; usb_give(); return; }
  U.acked++;
  if (U.slot == SLOT_EP1) { U.tog1 ^= 1; U.reports++; }
  else {
    U.tog0 ^= 1;
    if (U.setAddr) { U.setAddr = false; usb_address(U.newAddr); }
  }
  U.slot = SLOT_FREE;
  usb_patch(U.patchArmed, NO_TOKEN);
  usb_next();
}

static void usb_poll(int sm, const uint16_t *w, int n) {
  int zeros = 0;
  for (int i = 0; i < n; i++) {
    if (sm) usb_rx1(w[i]); else usb_rx0(w[i]);
    zeros += w[i] == 0;
  }
  if (sm) return;
  if (n == 0 && U.flag) usb_free();                  // a packet that stopped without its token word: broken
  if (zeros >= 3 && !U.resetSeen) { U.st = 0; U.resetSeen = true; usb_free(); usb_bus_reset(); }
  else if (zeros < n) U.resetSeen = false;
}

static bool usb_move(int8_t dx, int8_t dy, uint8_t buttons) {
  if (!U.config || U.repWaiting) return false;
  U.rep[0] = buttons; U.rep[1] = (uint8_t)dx; U.rep[2] = (uint8_t)dy; U.repWaiting = true;
  usb_next();
  return true;
}

static void usb_start(uint8_t patchTok, uint8_t patchEp0, uint8_t patchEp1, uint8_t patchArmed) {
  memset(&U, 0, sizeof(U));
  usbOutLen = 0;
  U.patchTok = patchTok; U.patchEp0 = patchEp0; U.patchEp1 = patchEp1; U.patchArmed = patchArmed;
  U.protocol = 1;
  usb_patch(patchArmed, NO_TOKEN);
  usb_address(0);
}
