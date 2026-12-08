---
name: revisar-estados-cuenta
description: Revisa estados bancarios destinados al conciliador antes de aprobarlos o empaquetarlos. Contrasta archivos originales, períodos, movimientos, moneda y saldos con el lector de la aplicación. Úsalo al revisar descargas de estados de cuenta, incluso cuando solo se pide comprobar que carguen.
---

# Revisar estados de cuenta

Una carga sin excepciones acredita lectura técnica, no que el estado corresponda
al período solicitado ni que esté conciliado. Presenta las incidencias primero.

## Ejecutar

Trabaja desde la raíz de este repo, con `venv`. Revisa las instrucciones vigentes.
Los originales son de solo lectura. No uses la base real para probar cargas.

```bash
venv/bin/python .agents/skills/revisar-estados-cuenta/scripts/verificar_estados.py /ruta/descargas --salida /ruta/temporal/informe.json
```

El script descubre CSV/XLS/XLSX en el nivel inmediato de la carpeta, detecta el
banco por el contenido de los CSV y compara una extracción independiente con
los lectores actuales. Puede recibir archivos individuales en lugar de una
carpeta. Usa `--mes AAAA-MM` solo si ese mes fue indicado para todo el lote.
Sin esa opción, el mes del nombre se registra como expectativa provisional.
No impongas un mismo mes a un lote que incluye varios períodos.

La salida estándar resume cada archivo. El JSON conserva huellas, comprobaciones,
evidencia por fila, notas e incidencias. Código de salida 0 significa aprobado
en las comprobaciones implementadas; 1 indica pendientes o formatos sin soporte.
Un error de ejecución tampoco autoriza a declarar el lote correcto.

## Revisar la evidencia

- Mantén separados mes esperado y su origen, período de cabecera, fechas reales
  de movimientos y período devuelto por el lector. Un nombre no demuestra el mes.
- BAC puede mostrar fecha y saldo de descarga en su cabecera. Si el lector
  determina correctamente el mes por los movimientos, informa esa diferencia
  como resuelta, no afirmes que los movimientos pertenecen al mes de cabecera.
- Comprueba conteos y multiconjuntos de fecha, referencia, dirección e importe;
  esto detecta omisiones, duplicaciones o alteraciones del lector aunque cuadre
  el total. Verifica saldo inicial, saldos acumulados y saldo final con Decimal.
  Banrural no aporta saldo de apertura explícito: señala cuando se infiere del
  primer movimiento y no lo presentes como comprobación independiente de apertura.
- Un extracto vacío requiere revisión; no inventes operaciones ni cambies sus
  fechas para ajustarlas al nombre. Un saldo final ausente es desconocido, no cero.
- Investiga las advertencias del lector contra la fila original y el saldo.
  Una recuperación de comas solo se considera comprobada si coincide cada
  movimiento y pasan las comprobaciones de saldos. No silencies advertencias.
- Los CSV BI, BAC y Banrural tienen comprobaciones independientes automatizadas.
  XLS/XLSX y otros formatos quedan sin soporte en este script; inspecciónalos
  aparte si el pedido lo requiere y deja explícita la cobertura pendiente.
- Compara copias idénticas por SHA-256 y estados consecutivos de la misma cuenta
  y moneda cuando haya evidencia suficiente. No sumes descargas duplicadas.
  El script identifica duplicados; el contraste entre meses es una revisión
  adicional del informe, no una comprobación automatizada.

## Decidir y entregar

Usa los estados **aprobado**, **requiere revisión** y **no compatible** por archivo.
Si faltan archivos/períodos/cuentas esperados según el pedido, el lote queda
pendiente aunque todos los presentes pasen. No elijas copias por su fecha de
descarga sin contrastarlas. Si solo se pidió lectura técnica, informa ese resultado
por separado y expón también las discrepancias detectadas, sin ampliar permisos.

Cuando se pida empaquetar "si todo está bien", las incidencias sin resolver
impiden aprobar o empaquetar el lote. Entrega primero el detalle para resolverlo.
No omitas archivos problemáticos ni los renombres o corrijas silenciosamente.
Si el usuario autoriza expresamente empaquetar con incidencias, conserva originales
y adjunta el informe. Verifica contenido y bytes del ZIP por separado; su integridad
no demuestra validez contable. No crees ZIP si no fue solicitado.

El informe final debe indicar cantidades por estado, causas y siguientes acciones,
advertencias comprobadas y límites. Distingue siempre **lectura técnica**,
**consistencia del extracto** y **conciliación contra registros**. Una base temporal
vacía solo prueba el flujo técnico. No declares conciliación sin la base pertinente.

## Validar cambios en este skill

```bash
venv/bin/pytest -q tests/test_revision_estados_skill.py
```

Usa casos sintéticos sin datos bancarios reales: BAC con fecha de descarga de
otro mes, lector que devuelve un período equivocado, noviembre vacío con cabecera
de diciembre, saldo roto, moneda equivocada y movimientos omitidos/duplicados.
Después vuelve a ejecutar el script con los archivos solicitados y comprueba
que las huellas originales siguen iguales. No añadas extractos reales al repo.
