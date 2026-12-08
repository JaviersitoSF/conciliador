"""Auditoría de solo lectura; no abre bases ni corrige los archivos fuente."""

import argparse
import csv
import hashlib
import json
import re
import sys
from calendar import monthrange
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO))

MESES = {
    'ene': 1, 'enero': 1, 'feb': 2, 'febrero': 2, 'mar': 3, 'marzo': 3,
    'abr': 4, 'abril': 4, 'may': 5, 'mayo': 5, 'jun': 6, 'junio': 6,
    'jul': 7, 'julio': 7, 'ago': 8, 'agosto': 8, 'sep': 9, 'sept': 9,
    'septiembre': 9, 'setiembre': 9, 'oct': 10, 'octubre': 10,
    'nov': 11, 'noviembre': 11, 'dic': 12, 'diciembre': 12,
}
ZERO = Decimal('0.00')


def fecha(texto):
    for formato in ('%d/%m/%Y', '%d-%m-%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(str(texto).strip(), formato).date().isoformat()
        except ValueError:
            pass
    raise ValueError(f'Fecha no reconocida: {texto!r}')


def monto(texto):
    texto = str(texto).strip()
    if not texto:
        return ZERO
    if not re.fullmatch(r'-?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?', texto):
        raise ValueError(f'Importe no reconocido: {texto!r}')
    try:
        return Decimal(texto.replace(',', '')).quantize(Decimal('.01'))
    except InvalidOperation as exc:
        raise ValueError(f'Importe no reconocido: {texto!r}') from exc


def mes_nombre(nombre):
    patron = r'\b(' + '|'.join(MESES) + r')\b\D*(20\d{2}|\d{2})\b'
    hallados = re.findall(patron, nombre.casefold())
    if len(hallados) != 1:
        return None
    mes, anio = hallados[0]
    return f'{int(anio) + (2000 if len(anio) == 2 else 0):04d}-{MESES[mes]:02d}'


def extraer_fuente(ruta):
    datos = ruta.read_bytes()
    try:
        texto = datos.decode('utf-8-sig')
    except UnicodeDecodeError:
        texto = datos.decode('latin-1')
    filas = list(csv.reader(texto.splitlines()))
    fuente = dict(periodo=None, fecha_cabecera=None, saldo_inicial=None,
                  saldo_libros=None, moneda=None, cuenta=None, movimientos=[],
                  filas_reparadas=[], banco=None, fechas=[])
    for indice, fila in enumerate(filas):
        cols = {v.strip().casefold(): i for i, v in enumerate(fila)}
        if 'fecha de transacción' in cols:
            fuente['banco'] = 'BAC'
            campos = [v.strip().casefold() for v in filas[0]]
            valores = dict(zip(campos, [v.strip() for v in filas[1]]))
            fuente.update(fecha_cabecera=fecha(valores['fecha']) if valores['fecha'] else None,
                          saldo_inicial=monto(valores['saldo inicial']) if valores['saldo inicial'] else None,
                          saldo_libros=monto(valores['saldo en libros']) if valores['saldo en libros'] else None,
                          cuenta=valores['producto'], moneda=valores['moneda'])
            claves = ('fecha de transacción', 'referencia de transacción',
                      'débito de transacción', 'crédito de transacción',
                      'balance de transacción')
            break
        if {'fecha', 'tt', 'debe (usd)'} <= cols.keys() or (
            {'fecha', 'tt', 'debe (gtq)'} <= cols.keys()
        ):
            fuente['banco'] = 'Banco Industrial'
            moneda = 'USD' if 'debe (usd)' in cols else 'GTQ'
            fuente['moneda'] = moneda
            claves = ('fecha', 'no. doc', f'debe ({moneda.lower()})',
                      f'haber ({moneda.lower()})', f'saldo ({moneda.lower()})')
            break
        if {'fecha', 'saldo contable', 'débito (-)'} <= cols.keys():
            fuente['banco'] = 'Banrural'
            claves = ('fecha', 'referencia', 'débito (-)', 'crédito (+)', 'saldo contable')
            break
    else:
        raise ValueError('CSV sin un formato independiente reconocido de BI, BAC o Banrural')

    fuente['moneda'] = {'QTZ': 'GTQ'}.get(fuente['moneda'], fuente['moneda'])
    for fila in filas[:indice]:
        primera = fila[0].strip() if fila else ''
        periodo = re.fullmatch(r'Del\s+(\d{2}/\d{2}/\d{4})\s+al\s+(\d{2}/\d{2}/\d{4})', primera, re.I)
        if periodo:
            fuente['periodo'] = [fecha(p) for p in periodo.groups()]
        if primera.casefold().startswith('saldo inicial'):
            valor = primera.split(':', 1)[1].strip()
            fuente['saldo_inicial'] = monto(valor) if valor else None
        if primera.casefold().startswith('cuenta:'):
            cuenta = primera.split(':', 1)[1].strip()
            fuente['cuenta'] = cuenta.split('-')[0].strip()
            if fuente['banco'] == 'Banrural':
                fuente['moneda'] = cuenta.rsplit('-', 1)[-1].strip().upper()

    for numero, original in enumerate(filas[indice + 1:], indice + 2):
        if not original or not any(v.strip() for v in original):
            continue
        if original[0].strip().casefold() == 'resumen de estado bancario':
            break
        if fuente['banco'] == 'Banrural' and len(original) == 1 and original[0].strip().casefold() == 'confidencial':
            continue
        fila = original
        if len(fila) > len(cols) and fuente['banco'] != 'BAC':
            exceso = len(fila) - len(cols)
            fila = fila[:2] + [','.join(fila[2:3 + exceso])] + fila[3 + exceso:]
            fuente['filas_reparadas'].append(numero)
        if len(fila) != len(cols):
            raise ValueError(f'Fila {numero}: número de columnas inesperado')
        f, ref, debe, haber, saldo = [fila[cols[c]].strip() for c in claves]
        descripcion = fila[cols.get('descripción de transacción', cols.get('descripción'))].strip()
        if fuente['banco'] == 'Banrural':
            cheque = fila[cols['cheque propio / local / efectivo']].strip()
            if re.fullmatch(r'\d+(?:\.0+)?', cheque):
                ref = cheque
        try:
            f, debe, haber = fecha(f), monto(debe), monto(haber)
            if not saldo:
                raise ValueError('Saldo ausente')
            saldo = monto(saldo)
            if debe < 0 or haber < 0 or (debe != 0 and haber != 0):
                raise ValueError('Débito y crédito ambiguos o negativos')
        except ValueError as exc:
            raise ValueError(f'Fila {numero}: {exc}') from exc
        fuente['fechas'].append(f)
        fuente['movimientos'].append(dict(fila=numero, fecha=f, referencia=ref,
                                         descripcion=descripcion, debe=debe, haber=haber, saldo=saldo))
    return fuente


def clave_movimiento(fecha_mov, referencia, debe, haber, descripcion):
    descripcion = re.sub(r'\s*,\s*', ',', ' '.join(str(descripcion).split()))
    return fecha(fecha_mov), str(referencia).strip(), 'D' if debe else 'C', debe or haber, descripcion


def revisar(ruta, mes=None, lector=None):
    ruta = Path(ruta).resolve()
    resultado = dict(archivo=str(ruta), sha256=hashlib.sha256(ruta.read_bytes()).hexdigest(),
                     estado='requiere revisión', incidencias=[], notas=[],
                     mes_nombre=mes_nombre(ruta.stem),
                     mes_esperado=mes or mes_nombre(ruta.stem),
                     origen_mes='indicado' if mes else 'nombre provisional',
                     conciliacion='No ejecutada contra registros')
    problemas, notas = resultado['incidencias'], resultado['notas']
    if ruta.suffix.lower() != '.csv':
        resultado['estado'] = 'no compatible'
        problemas.append('El auditor independiente solo cubre CSV de BI, BAC y Banrural; requiere revisión aparte.')
        return resultado
    try:
        fuente = extraer_fuente(ruta)
    except (ValueError, KeyError, IndexError, csv.Error) as exc:
        problemas.append(f'No se pudo verificar la fuente: {exc}')
        return resultado
    movimientos = fuente.pop('movimientos')
    fechas = fuente.pop('fechas')
    meses = sorted({f[:7] for f in fechas})
    resultado['fuente'] = {**fuente, 'filas_transaccion': len(movimientos),
                           'movimientos': sum(bool(m['debe'] or m['haber']) for m in movimientos), 'meses': meses,
                           'primera_fecha': min(fechas) if fechas else None,
                           'ultima_fecha': max(fechas) if fechas else None}
    esperado = resultado['mes_esperado']
    if mes and resultado['mes_nombre'] and mes != resultado['mes_nombre']:
        problemas.append(f"El nombre indica {resultado['mes_nombre']}, distinto al mes solicitado {mes}.")
    if not esperado:
        problemas.append('No se determinó el mes esperado; falta confirmar el período solicitado.')
    if len(meses) > 1:
        problemas.append(f'Movimientos de varios meses: {meses}.')
    if esperado and meses and meses != [esperado]:
        problemas.append(f'Los movimientos no corresponden al mes esperado {esperado}: {meses}.')
    periodo = fuente['periodo']
    if periodo:
        if periodo[0] > periodo[1]:
            problemas.append(f'Período de cabecera invertido: {periodo}.')
        if esperado and any(f[:7] != esperado for f in periodo):
            problemas.append(f'Cabecera {periodo} distinta del mes esperado {esperado}.')
        fuera = [m['fila'] for m in movimientos if not periodo[0] <= m['fecha'] <= periodo[1]]
        if fuera:
            problemas.append(f'Movimientos fuera del período de cabecera en filas {fuera}.')
    if not any(m['debe'] or m['haber'] for m in movimientos):
        problemas.append('Sin movimientos: confirmar que el extracto está completo y corresponde al período.')
    if fechas != sorted(fechas):
        problemas.append('Las transacciones no están en orden cronológico; revisar el saldo de cierre.')
    inicial = fuente['saldo_inicial']
    if inicial is None and movimientos and fuente['banco'] == 'Banrural':
        primero = movimientos[0]
        inicial = primero['saldo'] + primero['debe'] - primero['haber']
        notas.append('Apertura inferida del primer movimiento; no verificada contra un saldo inicial explícito.')
    if inicial is None:
        problemas.append('Saldo inicial no disponible para comprobar el cierre.')
    saldo = inicial
    errores_saldo = []
    for m in movimientos:
        if saldo is not None:
            saldo += m['haber'] - m['debe']
            if saldo != m['saldo']:
                errores_saldo.append(dict(fila=m['fila'], calculado=saldo, informado=m['saldo']))
        # Después de señalar un fallo, contrasta la siguiente fila con su saldo previo real.
        saldo = m['saldo']
    if errores_saldo:
        problemas.append(f'Saldos acumulados inconsistentes en {len(errores_saldo)} filas.')
    debe = sum((m['debe'] for m in movimientos), ZERO)
    haber = sum((m['haber'] for m in movimientos), ZERO)
    resultado['saldos'] = dict(inicial=inicial, debitos=debe, creditos=haber,
                               cierre_calculado=inicial + haber - debe if inicial is not None else None,
                               cierre_fuente=movimientos[-1]['saldo'] if movimientos else None,
                               errores=errores_saldo)
    try:
        if lector is None:
            from conciliador.analytics import _leer_estado_cuenta
            lector = _leer_estado_cuenta
        estado = lector(ruta, fuente['banco'])
    except Exception as exc:
        problemas.append(f'El lector de la aplicación falló: {type(exc).__name__}: {exc}')
        return resultado
    resultado['lector'] = {k: estado.get(k) for k in (
        'fecha_inicio', 'fecha_fin', 'moneda', 'saldo_inicial', 'saldo_final',
        'filas_invalidas', 'advertencias')}
    if estado.get('filas_invalidas'):
        problemas.append('El lector informa filas inválidas; consultar el detalle del informe.')
    if estado.get('moneda') != fuente['moneda']:
        problemas.append('La moneda del lector difiere de la fuente.')
    if fuente['cuenta']:
        normalizar = lambda c: re.sub(r'\D', '', str(c or '')).lstrip('0')
        cuenta_fuente, cuenta_lector = normalizar(fuente['cuenta']), normalizar(estado.get('cuenta_numero'))
        if not cuenta_fuente or cuenta_fuente != cuenta_lector:
            problemas.append('La cuenta del lector difiere de la fuente.')
    periodo_lector = [estado.get('fecha_inicio'), estado.get('fecha_fin')]
    if fuente['banco'] == 'BAC' and len(meses) == 1:
        anio, mes_num = map(int, meses[0].split('-'))
        fin = fuente['fecha_cabecera']
        if not fin or fin[:7] != meses[0]:
            fin = f'{meses[0]}-{monthrange(anio, mes_num)[1]:02d}'
        periodo_fuente = [f'{meses[0]}-01', fin]
        if (fuente['fecha_cabecera'] or '')[:7] != meses[0]:
            notas.append('BAC: fecha de cabecera de otro mes; período contrastado con las fechas reales de los movimientos.')
    else:
        periodo_fuente = periodo
    if not periodo_fuente or periodo_fuente != periodo_lector:
        problemas.append(f'Período del lector {periodo_lector} no coincide con el período verificado {periodo_fuente}.')
    if estado.get('saldo_inicial') != inicial:
        problemas.append('Saldo inicial del lector distinto al verificado en la fuente.')
    if not movimientos or estado.get('saldo_final') != movimientos[-1]['saldo']:
        problemas.append('Saldo final ausente o distinto al último saldo de transacción.')
    if fuente['banco'] == 'BAC' and movimientos and fuente['saldo_libros'] != movimientos[-1]['saldo']:
        notas.append('BAC: Saldo en Libros difiere del último balance; el cierre se comprueba con los movimientos.')
    originales = Counter(clave_movimiento(m['fecha'], m['referencia'], m['debe'], m['haber'], m['descripcion'])
                         for m in movimientos if m['debe'] or m['haber'])
    interpretados = Counter()
    for categoria in ('cheques', 'otros_cargos', 'depositos', 'notas_credito', 'notas_debito'):
        grupo = estado.get(categoria, [])
        if hasattr(grupo, 'to_dict'):
            grupo = grupo.to_dict('records')
        for m in grupo:
            try:
                importe = monto(m['Monto'])
                es_debito = categoria in ('cheques', 'otros_cargos', 'notas_debito')
                interpretados[clave_movimiento(m['fecha'], m['Num_cheque'],
                                              importe if es_debito else ZERO,
                                              ZERO if es_debito else importe,
                                              m.get('descripcion', ''))] += 1
            except (ValueError, KeyError) as exc:
                problemas.append(f'Movimiento interpretado inválido: {exc}')
    resultado['comparacion_movimientos'] = dict(fuente=sum(originales.values()),
                                               lector=sum(interpretados.values()),
                                               faltantes=sum((originales - interpretados).values()),
                                               sobrantes=sum((interpretados - originales).values()))
    if originales != interpretados:
        problemas.append('Hay movimientos omitidos, duplicados o alterados por el lector.')
    if fuente['filas_reparadas'] or estado.get('advertencias'):
        if not problemas:
            notas.append('Recuperación de columnas contrastada con cada movimiento y los saldos acumulados.')
        else:
            problemas.append('Recuperación/advertencias del lector pendientes de revisión con las incidencias anteriores.')
    if hashlib.sha256(ruta.read_bytes()).hexdigest() != resultado['sha256']:
        problemas.append('El archivo cambió durante la revisión; repetir sobre una versión estable.')
    if not problemas:
        resultado['estado'] = 'aprobado'
    return resultado


def revisar_lote(rutas, mes=None):
    informes = [revisar(ruta, mes) for ruta in rutas]
    vistos = {}
    for informe in informes:
        huella = informe['sha256']
        if huella in vistos:
            informe['duplicado_de'] = vistos[huella]
            informe['notas'].append('Copia idéntica: no contar de nuevo sus movimientos.')
        else:
            vistos[huella] = informe['archivo']
    return dict(aprobado=bool(informes) and all(r['estado'] == 'aprobado' for r in informes),
                resumen=dict(Counter(r['estado'] for r in informes)), archivos=informes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rutas', nargs='+', type=Path)
    parser.add_argument('--mes', help='Mes esperado para todo el lote, AAAA-MM')
    parser.add_argument('--salida', type=Path, help='Informe JSON, fuera de los originales')
    args = parser.parse_args()
    if args.mes:
        try:
            if not re.fullmatch(r'\d{4}-\d{2}', args.mes):
                raise ValueError()
            fecha(args.mes + '-01')
        except ValueError:
            parser.error('--mes debe ser AAAA-MM con mes válido')
    rutas = set()
    for ruta in args.rutas:
        if ruta.is_dir():
            rutas.update(p.resolve() for p in ruta.iterdir() if p.is_file() and p.suffix.lower() in {'.csv', '.xls', '.xlsx'})
        elif ruta.is_file():
            rutas.add(ruta.resolve())
        else:
            parser.error(f'Ruta inexistente: {ruta}')
    if args.salida and args.salida.resolve() in rutas:
        parser.error('La salida no puede sobrescribir un archivo fuente')
    informe = revisar_lote(sorted(rutas), args.mes)
    print('LOTE APROBADO' if informe['aprobado'] else 'LOTE NO APROBADO', '| Resumen:', informe['resumen'])
    prioridad = {'requiere revisión': 0, 'no compatible': 1, 'aprobado': 2}
    for r in sorted(informe['archivos'], key=lambda r: (prioridad[r['estado']], r['archivo'])):
        fuente = r.get('fuente', {})
        print(f"{r['estado'].upper()}: {Path(r['archivo']).name} | mes esperado: {r['mes_esperado']} | movimientos: {fuente.get('movimientos', '?')} | meses reales: {fuente.get('meses', [])}")
        for problema in r['incidencias']:
            print('  PENDIENTE:', problema)
        for nota in r['notas']:
            print('  NOTA:', nota)
    if not informe['archivos']:
        print('No se encontraron estados; el lote no está aprobado.')
    if args.salida:
        args.salida.parent.mkdir(parents=True, exist_ok=True)
        with args.salida.open('x', encoding='utf-8') as salida:
            json.dump(informe, salida, ensure_ascii=False, indent=2, default=str)
            salida.write('\n')
    return 0 if informe['aprobado'] else 1


if __name__ == '__main__':
    sys.exit(main())
