RRXP communicator XP - OmniRig CAT
==================================

This is a small, separate CAT-control edition for Windows XP. It uses
OmniRig's COM interface, so OmniRig owns the radio's serial port and rig
definition. The existing RRXP communicator is unchanged.

Features
--------
- Connect to OmniRig Rig1 or Rig2.
- Read the selected VFO frequency and mode.
- Set VFO A/B frequency in MHz and set mode (CW, CW-R, USB, LSB, DATA-U,
  DATA-L, AM or FM).
- RRXP WebSocket (ws://localhost:4531/proxy) so RRXPV2 web pages such as
  https://k9ay.rrxp.be and https://beverages.rrxp.be follow the rig and can tune it ("RRXP Communicator
  volgen" in the web app).
- Does not transmit or control PTT.

Requirements
------------
- Windows XP SP3, 32-bit.
- OmniRig installed and configured with the correct rig definition and COM
  port.
- 32-bit Python 3.4.4 and the matching 32-bit pywin32 package to run the
  source. Python 3.4 is the last Python 3 release supporting Windows XP.

Run from source
---------------
Install the matching pywin32 distribution for Python 3.4, then run:

    C:\Python34\python.exe rrxp_xp.py

Build an executable
-------------------
Build on a 32-bit Windows XP machine with Python 3.4.4 and pywin32 installed.
Install PyInstaller 3.2.1 for that Python, open Command Prompt in this folder,
and run:

    build_xp.bat

The executable is written to dist\RRXP_XP.exe. Building on the target OS is
intentional: it lets PyInstaller use a bootloader compatible with Windows XP.

Use
---
1. Start OmniRig and confirm its selected rig is online.
2. Start RRXP_XP.exe (or rrxp_xp.py), select Rig1 or Rig2, then click
   Verbinden.
3. Select VFO A/B, enter the desired frequency in MHz, and click Instellen.
   Select a mode and click the adjacent Instellen button to change mode.

RRXPV2 web pages (k9ay.rrxp.be, beverages.rrxp.be)
---------------------------------------------------
At start-up the program listens on ws://127.0.0.1:4531/proxy, the address the
RRXPV2 web app (cat_worker.js) uses for the RRXP communicator. The bottom line
of the window shows the WebSocket state:

  RRXP WS: wacht op RRXP-pagina      listening, no page connected yet
  RRXP WS: 1 pagina('s) verbonden    a web page is connected
  RRXP WS: poort 4531 niet beschikbaar
      another program (usually the full RRXP communicator) already uses the
      port: close it, or set another port in rrxp_xp.ini and in the web app.

In the web app, switch on "RRXP Communicator volgen" in your profile and,
to tune the rig from the SDR, "ook naar rig sturen". The page reads VFO A
(channel 1), VFO B (channel 2) and the mode; writes go through OmniRig.
OmniRig has no RTTY mode: RTTY is set as DATA-L, RTTY-R as DATA-U.

Only pages listed in allowed_origins may connect (default
https://k9ay.rrxp.be, https://beverages.rrxp.be and https://*.rrxp.be). The browser must run on the same
PC unless host = 0.0.0.0 is set. Copy rrxp_xp.example.ini to rrxp_xp.ini to
change these settings. Remembering the login password ("paswoord onthouden")
is not supported by this edition.

Settings file (rrxp_xp.ini)
---------------------------
rrxp_xp.ini sits next to RRXP_XP.exe (or rrxp_xp.py); copy
rrxp_xp.example.ini to start. [omnirig] holds the chosen rig (1/2), the VFO
shown in the window (A/B) and auto_connect (connect at start-up). The program
writes rig and vfo back when you change them. The radio's COM port, speed and
rig type stay in OmniRig's own settings. [wsrigctl] holds the RRXP
WebSocket settings described above.

Frequency/mode writes depend on support in the selected OmniRig rig
definition. If a write fails, check that rig definition and OmniRig's status.
