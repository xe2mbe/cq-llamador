"""Llamador de CQ (voice keyer) para concursos de radioaficionados.

- Biblioteca de 5 audios (graba, escucha en la PC, transmite 1 vez o en bucle).
- Botón para volver a buscar dispositivos de audio y puertos COM sin reiniciar.
- PTT por VOX, RTS o DTR.
Teclas configurables (por defecto Enter inicia y Espacio detiene; Esc siempre detiene).
F1..F5 transmiten ese audio una vez.
"""
import json
import os
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
import wave

import numpy as np
import sounddevice as sd

try:
    import serial
    import serial.tools.list_ports
except ImportError:
    serial = None

SR = 48000
N_SLOTS = 5
CARPETA = os.path.join(os.path.expanduser("~"), "Documents", "cq-llamador")
CONFIG = os.path.join(CARPETA, "config.json")
WAV_VIEJO = os.path.join(os.path.expanduser("~"), "Documents", "cq-llamado.wav")
NOMBRES_DEF = ["CQ Test", "QRZ", "Gracias / 73", "Mi reporte", "Repito"]


def wav_path(i):
    return os.path.join(CARPETA, f"audio-{i + 1}.wav")


def escanear_audio():
    """Reinicia PortAudio para ver dispositivos nuevos (Bluetooth, USB)."""
    try:
        sd._terminate()
    except Exception:
        pass
    sd._initialize()


def dispositivos(tipo):
    res = []
    for i, d in enumerate(sd.query_devices()):
        if sd.query_hostapis(d["hostapi"])["name"] != "MME":
            continue
        canales = d["max_input_channels"] if tipo == "in" else d["max_output_channels"]
        if canales > 0 and "Asignador" not in d["name"]:
            res.append((i, d["name"]))
    return res


def puertos_com():
    if serial is None:
        return []
    return [p.device for p in serial.tools.list_ports.comports()]


def leer_wav(ruta):
    with wave.open(ruta, "rb") as w:
        sr = w.getframerate()
        datos = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return datos.astype(np.float32) / 32768.0, sr


def escribir_wav(ruta, audio, sr):
    with wave.open(ruta, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())


class App:
    def __init__(self, root):
        self.root = root
        root.title("Llamador CQ")
        root.geometry("640x720")
        os.makedirs(CARPETA, exist_ok=True)

        self.cfg = self.leer_config()
        self.audios = [None] * N_SLOTS
        self.rates = [SR] * N_SLOTS
        self.grabando = None          # índice del slot que se está grabando
        self.buf = []
        self.stream = None
        self.stop_evt = threading.Event()
        self.hilo = None
        self.ser = None

        f = ttk.Frame(root, padding=10)
        f.pack(fill="both", expand=True)

        # ---------- Dispositivos ----------
        fd = ttk.LabelFrame(f, text="Dispositivos", padding=8)
        fd.pack(fill="x")
        ttk.Label(fd, text="Micrófono para grabar:").grid(row=0, column=0, sticky="w")
        self.cb_in = ttk.Combobox(fd, state="readonly", width=48)
        self.cb_in.grid(row=0, column=1, sticky="we", padx=4)
        ttk.Label(fd, text="Salida hacia el radio:").grid(row=1, column=0, sticky="w")
        self.cb_out = ttk.Combobox(fd, state="readonly", width=48)
        self.cb_out.grid(row=1, column=1, sticky="we", padx=4)

        fp = ttk.Frame(fd)
        fp.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(fp, text="PTT:").pack(side="left")
        self.cb_ptt = ttk.Combobox(fp, state="readonly", width=12,
                                   values=["VOX (radio)", "RTS", "DTR"])
        self.cb_ptt.pack(side="left", padx=4)
        ttk.Label(fp, text="Puerto:").pack(side="left", padx=(8, 0))
        self.cb_com = ttk.Combobox(fp, state="readonly", width=8)
        self.cb_com.pack(side="left", padx=4)
        ttk.Button(fp, text="⟳ Buscar dispositivos", command=self.refrescar).pack(
            side="left", padx=(16, 0))
        ttk.Button(fp, text="↻ Reiniciar app", command=self.reiniciar).pack(
            side="left", padx=(6, 0))
        fd.columnconfigure(1, weight=1)

        # ---------- Biblioteca ----------
        fl = ttk.LabelFrame(f, text="Biblioteca de audios  (F1–F5 = transmitir una vez)",
                            padding=8)
        fl.pack(fill="x", pady=8)
        self.sel = tk.IntVar(value=self.cfg.get("slot", 0))
        self.nombres = []
        self.lbl_dur = []
        self.b_rec = []
        for i in range(N_SLOTS):
            ttk.Radiobutton(fl, variable=self.sel, value=i, text=f"F{i + 1}").grid(
                row=i, column=0, sticky="w")
            e = ttk.Entry(fl, width=20)
            e.insert(0, self.cfg.get("nombres", NOMBRES_DEF)[i])
            e.grid(row=i, column=1, padx=4, pady=2)
            e.bind("<FocusOut>", lambda ev: self.guardar_config())
            self.nombres.append(e)
            lb = ttk.Label(fl, text="—", width=8)
            lb.grid(row=i, column=2)
            self.lbl_dur.append(lb)
            b = ttk.Button(fl, text="● Grabar", width=10, command=lambda k=i: self.toggle_grabar(k))
            b.grid(row=i, column=3, padx=2)
            self.b_rec.append(b)
            ttk.Button(fl, text="▶ PC", width=6, command=lambda k=i: self.oir(k)).grid(
                row=i, column=4, padx=2)
            ttk.Button(fl, text="TX 1 vez", width=9, command=lambda k=i: self.iniciar(k, False)).grid(
                row=i, column=5, padx=2)

        # ---------- Tiempos ----------
        ft = ttk.LabelFrame(f, text="Bucle", padding=8)
        ft.pack(fill="x")
        ttk.Label(ft, text="Escuchar entre llamados (s):").grid(row=0, column=0, sticky="w")
        self.sp_pausa = ttk.Spinbox(ft, from_=1, to=60, width=5)
        self.sp_pausa.set(self.cfg.get("pausa", 4))
        self.sp_pausa.grid(row=0, column=1, padx=4, sticky="w")
        ttk.Label(ft, text="Volumen salida (%):").grid(row=1, column=0, sticky="w")
        self.sc_vol = ttk.Scale(ft, from_=5, to=100, orient="horizontal", length=220,
                                command=lambda v: self.lbl_vol.config(text=f"{float(v):.0f}%"))
        self.sc_vol.grid(row=1, column=1, sticky="w", padx=4)
        self.lbl_vol = ttk.Label(ft, text="")
        self.lbl_vol.grid(row=1, column=2)
        self.sc_vol.set(self.cfg.get("volumen", 70))
        ttk.Label(ft, text="Parar solo tras (min):").grid(row=2, column=0, sticky="w")
        self.sp_max = ttk.Spinbox(ft, from_=1, to=240, width=5)
        self.sp_max.set(self.cfg.get("max_min", 30))
        self.sp_max.grid(row=2, column=1, padx=4, sticky="w")

        # ---------- Teclas ----------
        self.teclas = {"iniciar": self.cfg.get("tecla_iniciar", "Return"),
                      "detener": self.cfg.get("tecla_detener", "space")}
        self.capturando = None
        fk = ttk.LabelFrame(f, text="Teclas  (Esc siempre detiene)", padding=8)
        fk.pack(fill="x", pady=(8, 0))
        self.lbl_tecla = {}
        for fila, (clave, texto) in enumerate([("iniciar", "Iniciar bucle:"),
                                               ("detener", "Detener:")]):
            ttk.Label(fk, text=texto).grid(row=0, column=fila * 3, sticky="w",
                                           padx=(0 if fila == 0 else 20, 4))
            lb = tk.Label(fk, text="", width=10, relief="sunken", bg="white",
                          font=("Segoe UI", 10, "bold"))
            lb.grid(row=0, column=fila * 3 + 1)
            self.lbl_tecla[clave] = lb
            ttk.Button(fk, text="Cambiar", command=lambda c=clave: self.capturar(c)).grid(
                row=0, column=fila * 3 + 2, padx=4)

        # ---------- Botones grandes ----------
        self.b_cq = tk.Button(f, text="", bg="#2e7d32",
                              fg="white", font=("Segoe UI", 15, "bold"),
                              command=lambda: self.iniciar(self.sel.get(), True))
        self.b_cq.pack(fill="x", pady=(10, 4), ipady=6)
        self.b_stop = tk.Button(f, text="", bg="#c62828", fg="white",
                                font=("Segoe UI", 16, "bold"), command=self.detener)
        self.b_stop.pack(fill="x", pady=4, ipady=12)
        self.estado = tk.Label(f, text="", font=("Segoe UI", 14, "bold"))
        self.estado.pack(pady=6)
        self.mostrar_teclas()

        # Que Espacio/Enter no "presionen" el botón que tenga el foco.
        for clase in ("TButton", "Button", "TRadiobutton", "Radiobutton"):
            root.unbind_class(clase, "<Key-space>")
            root.unbind_class(clase, "<Key-Return>")
        root.bind("<KeyPress>", self.on_tecla)
        root.protocol("WM_DELETE_WINDOW", self.salir)

        self.migrar_viejo()
        self.cargar_audios()
        self.llenar_dispositivos(primera=True)
        self.set_estado("Listo", "black")

    # ---------- configuración ----------
    def leer_config(self):
        try:
            with open(CONFIG, encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return {}

    def guardar_config(self):
        try:
            self.cfg.update({
                "entrada": self.cb_in.get(),
                "salida": self.cb_out.get(),
                "ptt": self.cb_ptt.get(),
                "com": self.cb_com.get(),
                "nombres": [e.get() for e in self.nombres],
                "slot": self.sel.get(),
                "pausa": self.sp_pausa.get(),
                "volumen": float(self.sc_vol.get()),
                "max_min": self.sp_max.get(),
            })
            with open(CONFIG, "w", encoding="utf-8") as fh:
                json.dump(self.cfg, fh, ensure_ascii=False, indent=1)
        except Exception:
            pass

    def migrar_viejo(self):
        if os.path.exists(WAV_VIEJO) and not os.path.exists(wav_path(0)):
            try:
                os.replace(WAV_VIEJO, wav_path(0))
            except Exception:
                pass

    # ---------- dispositivos ----------
    def llenar_dispositivos(self, primera=False):
        prev_in = self.cb_in.get() or self.cfg.get("entrada", "")
        prev_out = self.cb_out.get() or self.cfg.get("salida", "")
        prev_com = self.cb_com.get() or self.cfg.get("com", "COM13")
        self.ins = dispositivos("in")
        self.outs = dispositivos("out")
        self.cb_in["values"] = [n for _, n in self.ins]
        self.cb_out["values"] = [n for _, n in self.outs]
        coms = puertos_com()
        self.cb_com["values"] = coms

        def elegir(cb, lista, previo, preferir, evitar):
            nombres = [n for _, n in lista]
            if previo in nombres:
                cb.set(previo)
                return
            for n in nombres:
                if preferir and preferir in n:
                    cb.set(n)
                    return
            for n in nombres:
                if not evitar or evitar not in n:
                    cb.set(n)
                    return
            cb.set(nombres[0] if nombres else "")

        elegir(self.cb_in, self.ins, prev_in, None, "USB PnP")
        elegir(self.cb_out, self.outs, prev_out, "USB PnP", None)
        if prev_com in coms:
            self.cb_com.set(prev_com)
        elif coms:
            self.cb_com.set(coms[0])
        if primera:
            self.cb_ptt.set(self.cfg.get("ptt", "VOX (radio)"))

    def refrescar(self):
        if self.ocupado():
            self.set_estado("Detén primero para buscar dispositivos", "#c62828")
            return
        try:
            escanear_audio()
        except Exception as e:
            messagebox.showerror("Error", f"No pude reiniciar el audio:\n{e}")
            return
        self.llenar_dispositivos()
        self.set_estado(f"{len(self.ins)} micrófono(s), {len(self.outs)} salida(s), "
                        f"{len(self.cb_com['values'])} puerto(s)", "black")

    def dev_id(self, cb, lista):
        nombre = cb.get()
        for i, n in lista:
            if n == nombre:
                return i
        raise RuntimeError(f"No encuentro el dispositivo '{nombre}'. Presiona Buscar dispositivos.")

    # ---------- audio ----------
    def cargar_audios(self):
        for i in range(N_SLOTS):
            if os.path.exists(wav_path(i)):
                try:
                    self.audios[i], self.rates[i] = leer_wav(wav_path(i))
                except Exception:
                    self.audios[i] = None
            self.mostrar_dur(i)

    def mostrar_dur(self, i):
        a = self.audios[i]
        self.lbl_dur[i].config(text="—" if a is None else f"{len(a) / self.rates[i]:.1f} s")

    def ocupado(self):
        return self.grabando is not None or (self.hilo is not None and self.hilo.is_alive())

    def toggle_grabar(self, i):
        if self.grabando is None:
            if self.ocupado():
                return
            try:
                dev = self.dev_id(self.cb_in, self.ins)
                self.buf = []
                self.stream = sd.InputStream(device=dev, channels=1, samplerate=SR,
                                             callback=lambda d, *a: self.buf.append(d.copy()))
                self.stream.start()
            except Exception as e:
                messagebox.showerror("Error", f"No pude abrir el micrófono:\n{e}")
                return
            self.grabando = i
            self.b_rec[i].config(text="■ Terminar")
            self.set_estado(f"GRABANDO F{i + 1}: {self.nombres[i].get()}", "#c62828")
        elif self.grabando == i:
            self.stream.stop()
            self.stream.close()
            self.grabando = None
            self.b_rec[i].config(text="● Grabar")
            if not self.buf:
                return
            a = np.concatenate(self.buf)[:, 0]
            pico = np.abs(a).max()
            umbral = max(0.02, pico * 0.05)
            idx = np.where(np.abs(a) > umbral)[0]
            if len(idx) == 0:
                self.set_estado("No se escuchó nada, revisa el micrófono", "#c62828")
                return
            a = a[max(0, idx[0] - SR // 10): idx[-1] + SR // 5]
            a = a / np.abs(a).max() * 0.9
            self.audios[i] = a.astype(np.float32)
            self.rates[i] = SR
            escribir_wav(wav_path(i), self.audios[i], SR)
            self.mostrar_dur(i)
            self.guardar_config()
            self.set_estado(f"F{i + 1} guardado ({len(a) / SR:.1f} s)", "black")

    def oir(self, i):
        if self.audios[i] is not None and not self.ocupado():
            sd.play(self.audios[i], self.rates[i])

    # ---------- PTT ----------
    def ptt(self, on):
        if self.ser is None:
            return
        if self.cb_ptt.get() == "RTS":
            self.ser.rts = on
        else:
            self.ser.dtr = on

    def abrir_ptt(self):
        if self.cb_ptt.get().startswith("VOX"):
            return True
        if serial is None:
            messagebox.showerror("Error", "Falta pyserial")
            return False
        try:
            self.ser = serial.Serial()
            self.ser.port = self.cb_com.get()
            self.ser.rts = False
            self.ser.dtr = False
            self.ser.open()
            self.ser.rts = False
            self.ser.dtr = False
            return True
        except Exception as e:
            self.ser = None
            msg = str(e)
            if "Acceso denegado" in msg or "PermissionError" in msg:
                msg = (f"{self.cb_com.get()} está ocupado por otro programa "
                       "(¿el log tiene conectado el radio?).\n\n" + msg)
            messagebox.showerror("PTT", msg)
            return False

    def cerrar_ptt(self):
        if self.ser:
            try:
                self.ser.rts = False
                self.ser.dtr = False
                self.ser.close()
            except Exception:
                pass
            self.ser = None

    # ---------- transmisión ----------
    NOMBRES_TECLA = {"Return": "Enter", "space": "Espacio", "KP_Enter": "Enter (num)",
                     "Escape": "Esc", "Prior": "RePág", "Next": "AvPág",
                     "Insert": "Insert", "Delete": "Supr", "Home": "Inicio", "End": "Fin"}

    def nombre_tecla(self, k):
        return self.NOMBRES_TECLA.get(k, k.upper() if len(k) == 1 else k)

    def mostrar_teclas(self):
        ki, kd = (self.nombre_tecla(self.teclas[c]) for c in ("iniciar", "detener"))
        self.lbl_tecla["iniciar"].config(text=ki, bg="white")
        self.lbl_tecla["detener"].config(text=kd, bg="white")
        self.b_cq.config(text=f"INICIAR BUCLE  ({ki})")
        self.b_stop.config(text=f"DETENER  ({kd} / Esc)")

    def capturar(self, clave):
        if self.ocupado():
            return
        self.capturando = clave
        self.lbl_tecla[clave].config(text="oprime...", bg="#fff59d")
        self.root.focus_set()
        self.set_estado("Oprime la tecla nueva (Esc cancela)", "#555")

    def on_tecla(self, e):
        k = e.keysym
        if k in ("Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R"):
            return
        # Capturando una tecla nueva
        if self.capturando:
            clave, self.capturando = self.capturando, None
            if k != "Escape":
                self.teclas[clave] = k
                self.cfg["tecla_" + clave] = k
                self.guardar_config()
                self.set_estado(f"Tecla para {clave}: {self.nombre_tecla(k)}", "black")
            else:
                self.set_estado("Sin cambios", "black")
            self.mostrar_teclas()
            return "break"
        # Esc siempre detiene
        if k == "Escape":
            self.detener()
            return "break"
        # Escribiendo un nombre: dejar que las teclas escriban
        if (isinstance(e.widget, (ttk.Entry, tk.Entry, ttk.Spinbox))
                and not isinstance(e.widget, ttk.Combobox)):
            if k in ("Return", "KP_Enter"):
                self.root.focus_set()
                self.guardar_config()
                return "break"
            if e.char and e.char.isprintable():
                return
        if k == self.teclas["detener"] and self.ocupado():
            self.detener()
            return "break"
        if k == self.teclas["iniciar"] and not self.ocupado():
            self.iniciar(self.sel.get(), True)
            return "break"
        if k == self.teclas["detener"]:
            return "break"
        if k in [f"F{i + 1}" for i in range(N_SLOTS)]:
            self.iniciar(int(k[1:]) - 1, False)
            return "break"

    def iniciar(self, i, bucle):
        if self.audios[i] is None:
            messagebox.showwarning("Sin audio", f"F{i + 1} no tiene audio grabado.")
            return
        if self.ocupado():
            return
        try:
            self.dev_out = self.dev_id(self.cb_out, self.outs)
        except Exception as e:
            messagebox.showerror("Error", str(e))
            return
        if not self.abrir_ptt():
            return
        self.guardar_config()
        self.stop_evt.clear()
        self.root.focus_set()
        self.hilo = threading.Thread(target=self.transmitir, args=(i, bucle), daemon=True)
        self.hilo.start()

    def transmitir(self, i, bucle):
        sr = self.rates[i]
        datos = self.audios[i] * (float(self.sc_vol.get()) / 100.0)
        dur = len(datos) / sr
        pausa = float(self.sp_pausa.get())
        limite = time.time() + float(self.sp_max.get()) * 60
        nombre = self.nombres[i].get()
        n = 0
        try:
            while not self.stop_evt.is_set():
                if time.time() > limite:
                    self.ui_estado("Tiempo máximo alcanzado", "#555")
                    break
                n += 1
                self.ui_estado(f"TX ● {nombre}" + (f"  #{n}" if bucle else ""), "#c62828")
                self.ptt(True)
                if self.stop_evt.wait(0.15):
                    break
                sd.play(datos, sr, device=self.dev_out)
                t0 = time.time()
                while time.time() - t0 < dur + 0.05:
                    if self.stop_evt.wait(0.03):
                        break
                sd.stop()
                self.ptt(False)
                if self.stop_evt.is_set() or not bucle:
                    break
                fin = time.time() + pausa
                while time.time() < fin:
                    falta = fin - time.time()
                    self.ui_estado(f"RX  escuchando... {falta:.0f} s", "#2e7d32")
                    if self.stop_evt.wait(min(0.25, max(falta, 0.01))):
                        break
        except Exception as e:
            self.ui_estado(f"Error: {e}", "#c62828")
        finally:
            sd.stop()
            try:
                self.ptt(False)
            except Exception:
                pass
            self.cerrar_ptt()
            if self.stop_evt.is_set():
                self.ui_estado(f"DETENIDO ({n} transmisión(es))", "black")
            elif not bucle:
                self.ui_estado(f"Listo: {nombre} transmitido", "black")

    def detener(self):
        self.stop_evt.set()
        sd.stop()
        try:
            self.ptt(False)
        except Exception:
            pass

    def ui_estado(self, txt, color):
        self.root.after(0, self.set_estado, txt, color)

    def set_estado(self, txt, color):
        self.estado.config(text=txt, fg=color)

    def reiniciar(self):
        self.salir()
        import subprocess
        import sys
        exe = sys.executable
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(w):
            exe = w
        subprocess.Popen([exe, os.path.abspath(__file__)])

    def salir(self):
        self.detener()
        if self.grabando is not None and self.stream:
            self.stream.stop()
            self.stream.close()
        if self.hilo:
            self.hilo.join(timeout=1)
        self.cerrar_ptt()
        self.guardar_config()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
