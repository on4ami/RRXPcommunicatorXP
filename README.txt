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

Frequency/mode writes depend on support in the selected OmniRig rig
definition. If a write fails, check that rig definition and OmniRig's status.
