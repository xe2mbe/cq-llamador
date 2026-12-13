# Llamador CQ

Llamador de voz (*voice keyer*) para concursos de radioaficionados en fonía, hecho en Python para Windows.

Grabas tus mensajes con el micrófono de la PC y el programa los transmite por la interfaz de audio del radio, activando el PTT. En modo bucle transmite, escucha unos segundos y repite, hasta que lo detienes al oír una estación.

## Funciones

- **Biblioteca de 5 audios** (F1–F5): CQ, QRZ, 73, reporte, etc. Cada uno se puede grabar, escuchar en la PC, transmitir una vez o en bucle.
- **Bucle de CQ** con pausa de escucha configurable y paro automático tras N minutos.
- **PTT** por VOX del radio, o por las líneas **RTS** / **DTR** de un puerto COM (Digirig, interfaces con CP210x/FTDI, etc.).
- **Teclas configurables**: por defecto **Enter** inicia y **Espacio** detiene. **Esc** siempre detiene. Si eliges la misma tecla para ambas, funciona como interruptor.
- **Buscar dispositivos** sin reiniciar (útil al conectar audífonos Bluetooth o la interfaz USB) y botón para **reiniciar la app**.
- Al grabar recorta el silencio del inicio y del final y normaliza el nivel.
- Guarda dispositivos, PTT, puerto, volumen, nombres y teclas entre sesiones.

## Requisitos

- Windows con Python 3.9 o más reciente
- Interfaz de audio hacia el radio (por ejemplo una tarjeta USB tipo "USB PnP Sound Device")

```
pip install -r requirements.txt
```

## Uso

```
python cq-llamador.py
```

1. Elige el **micrófono** con el que vas a grabar y la **salida hacia el radio**.
2. Elige el **PTT**: VOX, o RTS/DTR y el puerto COM.
3. Graba tus mensajes con **● Grabar** / **■ Terminar** y revísalos con **▶ PC**.
4. Marca el audio de CQ y presiona **INICIAR BUCLE** (o Enter). Detén con Espacio o Esc.

Los audios y la configuración se guardan en `Documentos\cq-llamador\`.

## Notas

- El puerto COM solo lo puede usar un programa a la vez. Si el log o un programa de CAT tiene abierto el puerto, el PTT por RTS/DTR no funcionará: usa VOX o desconecta el radio en ese programa.
- Empieza con el volumen de salida bajo y súbelo vigilando el ALC del radio.
- El operador debe estar presente mientras el llamador transmite. Revisa también las reglas de cada concurso.

## Licencia

MIT
