# Reloj

Alarmas, cronómetro y temporizadores de AidyCOS.

- **Alarmas** a una hora, una sola vez o por días (L M X J V S D). Suenan aunque
  la ventana esté cerrada: el proceso se queda vigilando y arranca al iniciar
  sesión (`aidyreloj fondo`) solo si hay alarmas activas.
- **Cronómetro** con vueltas (`Espacio` inicia/pausa, `V` marca vuelta).
- **Temporizadores** varios a la vez, con pausa, reinicio y botones rápidos.
- Al sonar: aviso en la barra, sonido en bucle y botones *Detener* / *Posponer
  5 min*. Se calla solo a los 5 minutos.

El estado vive en `~/.local/share/aidycos/reloj.json` con horas absolutas, así
que un temporizador sigue contando aunque cierres la ventana.

## Por voz (Super+I)

- «pon un temporizador de cinco minutos», «temporizador de hora y media»,
  «avísame en diez minutos», «para el temporizador»
- «inicia el cronómetro», «pausa el cronómetro», «reinicia el cronómetro»,
  «marca una vuelta»
- «pon una alarma a las siete y media», «despiértame a las seis de la mañana»,
  «alarma de lunes a viernes a las siete», «apaga la alarma», «pospón la alarma»

## Terminal

```bash
aidyreloj                       # abrir la ventana
aidyreloj temporizador 5m       # también 90, 1h30m, 10:00
aidyreloj temporizador cancelar
aidyreloj cronometro iniciar    # pausar, reiniciar, cero, vuelta
aidyreloj alarma 07:30 --dias laborables --nombre Trabajo
aidyreloj alarma apagar 07:30
aidyreloj silenciar
aidyreloj estado
```
