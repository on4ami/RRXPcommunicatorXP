#!/usr/bin/env python
"""Small Windows XP-compatible CAT controller for OmniRig."""

from __future__ import print_function

import os
import sys

try:
    import configparser
except ImportError:
    import ConfigParser as configparser

import rrxp_ws

try:
    import tkinter as tk
    from tkinter import messagebox as tkMessageBox
    from tkinter import ttk
except ImportError:
    import Tkinter as tk
    import tkMessageBox
    import ttk


MODE_NAMES = {
    0x00800000: "CW",
    0x01000000: "CW-R",
    0x02000000: "USB",
    0x04000000: "LSB",
    0x08000000: "DATA-U",
    0x10000000: "DATA-L",
    0x20000000: "AM",
    0x40000000: "FM",
}
MODE_VALUES = dict((name, value) for value, name in MODE_NAMES.items())
ONLINE_STATUS = 4
CONFIG_NAME = "rrxp_xp.ini"


def app_dir():
    """Folder of the .exe (PyInstaller) or of this script."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def load_ws_config(path=None):
    """[wsrigctl] settings from rrxp_xp.ini next to the program (optional)."""
    cfg = configparser.RawConfigParser()
    cfg.read(path or os.path.join(app_dir(), CONFIG_NAME))

    def get(name, default):
        if cfg.has_option("wsrigctl", name):
            return cfg.get("wsrigctl", name).strip()
        return default

    enabled = get("enabled", "yes").lower() not in ("0", "no", "false", "off")
    try:
        port = int(get("port", str(rrxp_ws.DEFAULT_PORT)))
    except ValueError:
        port = rrxp_ws.DEFAULT_PORT
    return {
        "enabled": enabled,
        "host": get("host", rrxp_ws.DEFAULT_HOST) or rrxp_ws.DEFAULT_HOST,
        "port": port,
        "allowed_origins": rrxp_ws.parse_origins(
            get("allowed_origins", rrxp_ws.DEFAULT_ALLOWED_ORIGINS)),
    }


class OmniRigControl(object):
    """Owns the OmniRig COM connection and provides basic CAT operations."""

    def __init__(self):
        self.rig = None
        self.rig_number = None
        self._pythoncom = None
        self._omni = None

    def connect(self, rig_number):
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            omni = win32com.client.Dispatch("OmniRig.OmniRigX")
            rig = omni.Rig1 if int(rig_number) == 1 else omni.Rig2
        except Exception:
            pythoncom.CoUninitialize()
            raise

        self._pythoncom = pythoncom
        self._omni = omni
        self.rig = rig
        self.rig_number = int(rig_number)

    def disconnect(self):
        self.rig = None
        self._omni = None
        self.rig_number = None
        if self._pythoncom is not None:
            self._pythoncom.CoUninitialize()
            self._pythoncom = None

    def snapshot(self, vfo):
        if self.rig is None:
            raise RuntimeError("Niet verbonden met OmniRig")

        status = int(self.rig.Status)
        try:
            status_text = str(self.rig.StatusStr)
        except Exception:
            status_text = "Status {}".format(status)

        if status != ONLINE_STATUS:
            return {
                "online": False,
                "status": status_text,
                "frequency": None,
                "mode": None,
            }

        property_name = "FreqA" if vfo == "A" else "FreqB"
        frequency = int(getattr(self.rig, property_name))
        if vfo == "A" and frequency <= 0:
            frequency = int(self.rig.Freq)

        mode_value = int(self.rig.Mode)
        return {
            "online": True,
            "status": status_text,
            "frequency": frequency if frequency > 0 else None,
            "mode": MODE_NAMES.get(mode_value, "Onbekend"),
        }

    def read_both(self):
        """VFO A, VFO B and mode for the RRXP WebSocket clients."""
        if self.rig is None:
            raise RuntimeError("Niet verbonden met OmniRig")
        if int(self.rig.Status) != ONLINE_STATUS:
            return {"online": False}
        freq_a = int(self.rig.FreqA)
        if freq_a <= 0:
            freq_a = int(self.rig.Freq)
        freq_b = int(self.rig.FreqB)
        return {
            "online": True,
            "freq_a": freq_a if freq_a > 0 else None,
            "freq_b": freq_b if freq_b > 0 else None,
            "mode": MODE_NAMES.get(int(self.rig.Mode)),
        }

    def set_frequency(self, vfo, frequency_hz):
        if self.rig is None:
            raise RuntimeError("Niet verbonden met OmniRig")
        property_name = "FreqA" if vfo == "A" else "FreqB"
        setattr(self.rig, property_name, int(frequency_hz))

    def set_mode(self, mode):
        if self.rig is None:
            raise RuntimeError("Niet verbonden met OmniRig")
        value = MODE_VALUES.get(mode)
        if value is None:
            raise ValueError("Niet-ondersteunde mode: {}".format(mode))
        self.rig.Mode = value


class RRXPXPApp(object):
    def __init__(self, root):
        self.root = root
        self.radio = OmniRigControl()
        self.rig_var = tk.StringVar(value="1")
        self.vfo_var = tk.StringVar(value="A")
        self.frequency_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="USB")
        self.status_var = tk.StringVar(value="Niet verbonden")
        self.current_var = tk.StringVar(value="Frequentie: --   Mode: --")
        self.ws_var = tk.StringVar(value="RRXP WS: uit")

        self.rig_state = rrxp_ws.RigState()
        self.ws_config = load_ws_config()
        self.ws_server = None
        self._ws_text = None
        if self.ws_config["enabled"]:
            self.ws_server = rrxp_ws.WsRigctlServer(
                self.rig_state, self.ws_config["host"], self.ws_config["port"],
                self.ws_config["allowed_origins"])
            self.ws_server.start()

        root.title("RRXP communicator XP - OmniRig")
        root.geometry("390x280")
        root.resizable(False, False)
        self._build_ui()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()

    def _build_ui(self):
        frame = ttk.Frame(self.root, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frame, text="OmniRig").grid(row=0, column=0, sticky=tk.W)
        ttk.Label(frame, text="Rig").grid(row=1, column=0, sticky=tk.W, pady=5)
        ttk.OptionMenu(frame, self.rig_var, "1", "1", "2").grid(
            row=1, column=1, sticky=tk.W, pady=5)
        ttk.Button(frame, text="Verbinden", command=self.connect).grid(
            row=1, column=2, padx=6, pady=5)

        ttk.Label(frame, text="VFO").grid(row=2, column=0, sticky=tk.W, pady=5)
        ttk.OptionMenu(frame, self.vfo_var, "A", "A", "B",
                       command=self.vfo_changed).grid(row=2, column=1,
                                                       sticky=tk.W, pady=5)
        ttk.Label(frame, textvariable=self.current_var).grid(
            row=3, column=0, columnspan=3, sticky=tk.W, pady=(8, 12))

        ttk.Label(frame, text="Frequentie (MHz)").grid(
            row=4, column=0, sticky=tk.W, pady=5)
        self.frequency_entry = ttk.Entry(
            frame, textvariable=self.frequency_var, width=16)
        self.frequency_entry.grid(row=4, column=1, sticky=tk.W, pady=5)
        ttk.Button(frame, text="Instellen", command=self.set_frequency).grid(
            row=4, column=2, padx=6, pady=5)

        ttk.Label(frame, text="Mode").grid(row=5, column=0, sticky=tk.W, pady=5)
        ttk.OptionMenu(frame, self.mode_var, "USB", *sorted(MODE_VALUES)).grid(
            row=5, column=1, sticky=tk.W, pady=5)
        ttk.Button(frame, text="Instellen", command=self.set_mode).grid(
            row=5, column=2, padx=6, pady=5)

        ttk.Separator(frame).grid(row=6, column=0, columnspan=3,
                                  sticky=tk.EW, pady=8)
        ttk.Label(frame, textvariable=self.status_var).grid(
            row=7, column=0, columnspan=3, sticky=tk.W)
        ttk.Label(frame, textvariable=self.ws_var).grid(
            row=8, column=0, columnspan=3, sticky=tk.W, pady=(4, 0))

        frame.columnconfigure(1, weight=1)

    def connect(self):
        self.radio.disconnect()
        try:
            self.radio.connect(int(self.rig_var.get()))
            self.status_var.set("Verbonden met OmniRig Rig{}".format(
                self.radio.rig_number))
        except Exception as exc:
            self.status_var.set("Verbinding mislukt")
            tkMessageBox.showerror(
                "OmniRig verbinding mislukt",
                "{}\n\nControleer of OmniRig is geinstalleerd en "
                "Rig{} is geconfigureerd.".format(exc, self.rig_var.get()))
        self.refresh()

    def vfo_changed(self, _value=None):
        self.refresh()

    def set_frequency(self):
        try:
            mhz = float(self.frequency_var.get().replace(",", "."))
            frequency_hz = int(round(mhz * 1000000))
            if frequency_hz <= 0:
                raise ValueError("De frequentie moet groter zijn dan nul.")
            self.radio.set_frequency(self.vfo_var.get(), frequency_hz)
            self.status_var.set("Frequentie naar OmniRig verzonden")
        except Exception as exc:
            self.show_operation_error(exc)

    def set_mode(self):
        try:
            self.radio.set_mode(self.mode_var.get())
            self.status_var.set("Mode naar OmniRig verzonden")
        except Exception as exc:
            self.show_operation_error(exc)

    def show_operation_error(self, exc):
        self.status_var.set("Instellen mislukt")
        tkMessageBox.showerror(
            "CAT-instelling mislukt",
            "{}\n\nControleer de verbinding en de schrijfbare "
            "instellingen van de OmniRig-rigdefinitie.".format(exc))

    def sync_websocket(self):
        """Apply writes from RRXP web pages and publish the rig state.
        Runs in the Tk thread: only this thread touches OmniRig (COM)."""
        if self.radio.rig is None:
            self.rig_state.set_offline()
            return
        for request in self.rig_state.take_requests():
            try:
                if request[0] == "freq":
                    self.radio.set_frequency(request[1], request[2])
                else:
                    self.radio.set_mode(request[1])
            except Exception as exc:
                self.status_var.set("RRXP-opdracht mislukt: {}".format(exc))
        try:
            state = self.radio.read_both()
        except Exception:
            self.rig_state.set_offline()
            return
        if state["online"]:
            self.rig_state.update_from_rig(
                True, state["freq_a"], state["freq_b"], state["mode"])
        else:
            self.rig_state.set_offline()

    def ws_status_text(self):
        server = self.ws_server
        if server is None:
            return "RRXP WS: uit (rrxp_xp.ini)"
        host, port = server.address
        if not server.running:
            return "RRXP WS: poort {} niet beschikbaar ({})".format(
                port, server.error or "fout")
        clients = server.clients
        if clients:
            return "RRXP WS: {} pagina('s) verbonden op ws://{}:{}/proxy".format(
                clients, host, port)
        return "RRXP WS: wacht op RRXP-pagina (ws://{}:{}/proxy)".format(host, port)

    def refresh(self):
        self.sync_websocket()
        text = self.ws_status_text()
        if text != self._ws_text:
            self._ws_text = text
            self.ws_var.set(text)
        if self.radio.rig is not None:
            try:
                state = self.radio.snapshot(self.vfo_var.get())
                self.status_var.set(state["status"])
                if state["online"]:
                    frequency = state["frequency"]
                    if frequency is not None:
                        self.current_var.set(
                            "VFO {}: {:.6f} MHz   Mode: {}".format(
                                self.vfo_var.get(),
                                frequency / 1000000.0,
                                state["mode"]))
                        if self.root.focus_get() is not self.frequency_entry:
                            self.frequency_var.set(
                                "{:.6f}".format(frequency / 1000000.0))
                    else:
                        self.current_var.set("Frequentie: --   Mode: {}".format(
                            state["mode"]))
            except Exception as exc:
                self.status_var.set("OmniRig uitlezen mislukt: {}".format(exc))
        self.root.after(250, self.refresh)

    def close(self):
        if self.ws_server is not None:
            self.ws_server.stop()
        self.rig_state.set_offline()
        self.radio.disconnect()
        self.root.destroy()


def main():
    root = tk.Tk()
    RRXPXPApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
