"""Pruebas de decisiones del auditor con extractos sintéticos, sin cuentas reales."""

import importlib.util
import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from conciliador.analytics import _leer_estado_cuenta

SCRIPT = Path(__file__).resolve().parents[1] / '.agents/skills/revisar-estados-cuenta/scripts/verificar_estados.py'
spec = importlib.util.spec_from_file_location('auditor_estados', SCRIPT)
auditor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(auditor)


def bi(tmp_path, nombre='BI DOLARES NOVIEMBRE 26.csv', periodo='01/11/2026 al 30/11/2026', movimientos=None):
    if movimientos is None:
        movimientos = ['10-11-2026,NC,ABONO,1,,50.00,150.00',
                       '12-11-2026,ND,CARGO,2,20.00,,130.00']
    ruta = tmp_path / nombre
    ruta.write_text('\n'.join([
        'Cuenta: 001234 - EJEMPLO', 'Saldo inicial (USD): 100.00',
        f'Del {periodo}',
        'Fecha,TT,Descripción,No. Doc,Debe (USD),Haber (USD),Saldo (USD)',
        *movimientos,
    ]), encoding='latin-1')
    return ruta


def bac(tmp_path):
    ruta = tmp_path / 'BAC OCTUBRE 26.csv'
    ruta.write_text('\n'.join([
        'Nombre,Producto,Moneda,Saldo Inicial,Saldo en Libros,Fecha',
        'EJEMPLO,1234,QTZ,100.00,999.00,30/11/2026',
        'Fecha de Transacción,Referencia de Transacción,Código de Transacción,Descripción de Transacción,Débito de Transacción,Crédito de Transacción,Balance de Transacción',
        '10/10/2026,1,DP,ABONO,0.00,50.00,150.00',
    ]), encoding='latin-1')
    return ruta


def test_extracto_correcto_se_aprueba_y_no_abre_base(tmp_path, monkeypatch):
    from conciliador import storage

    def prohibido(*args, **kwargs):
        raise AssertionError('El auditor no debe abrir una base de datos')

    monkeypatch.setattr(storage, 'conectar_db', prohibido)
    ruta = bi(tmp_path)
    antes = ruta.read_bytes()
    r = auditor.revisar(ruta)
    assert r['estado'] == 'aprobado'
    assert r['saldos']['cierre_calculado'] == r['saldos']['cierre_fuente'] == 130
    assert r['comparacion_movimientos'] == dict(fuente=2, lector=2, faltantes=0, sobrantes=0)
    assert ruta.read_bytes() == antes


def test_noviembre_vacio_con_cabecera_de_diciembre_no_se_aprueba(tmp_path):
    ruta = bi(tmp_path, periodo='01/12/2026 al 31/12/2026', movimientos=[])
    r = auditor.revisar(ruta)
    assert r['estado'] == 'requiere revisión'
    assert r['mes_esperado'] == '2026-11'
    assert r['fuente']['periodo'] == ['2026-12-01', '2026-12-31']
    assert r['lector']['saldo_final'] is None
    assert len(r['incidencias']) >= 3
    assert not auditor.revisar_lote([ruta])['aprobado']


def test_bac_usa_fechas_reales_aunque_la_cabecera_diga_otro_mes(tmp_path):
    r = auditor.revisar(bac(tmp_path))
    assert r['estado'] == 'aprobado'
    assert r['fuente']['fecha_cabecera'] == '2026-11-30'
    assert r['fuente']['meses'] == ['2026-10']
    assert r['lector']['fecha_fin'] == '2026-10-31'
    assert r['notas']


def test_bac_lector_con_periodo_erroneo_no_puede_validarse_a_si_mismo(tmp_path):
    def lector_roto(ruta, banco):
        r = _leer_estado_cuenta(ruta, banco)
        r.update(fecha_inicio='2026-11-01', fecha_fin='2026-11-30')
        return r

    r = auditor.revisar(bac(tmp_path), lector=lector_roto)
    assert r['estado'] == 'requiere revisión'
    assert r['fuente']['meses'] == ['2026-10']


def test_bac_sin_fecha_de_cabecera_contrasta_movimientos(tmp_path):
    ruta = bac(tmp_path)
    ruta.write_text(ruta.read_text(encoding='latin-1').replace('30/11/2026', ''), encoding='latin-1')
    assert auditor.revisar(ruta)['estado'] == 'aprobado'


def test_bac_solo_filas_cero_requiere_confirmar_ausencia_de_movimientos(tmp_path):
    ruta = bac(tmp_path)
    ruta.write_text(ruta.read_text(encoding='latin-1').replace('0.00,50.00,150.00', '0.00,0.00,100.00'), encoding='latin-1')
    r = auditor.revisar(ruta)
    assert r['fuente']['movimientos'] == 0
    assert r['estado'] == 'requiere revisión'


def test_saldo_inicial_ausente_no_se_convierte_en_cero(tmp_path):
    ruta = bi(tmp_path)
    ruta.write_text(ruta.read_text(encoding='latin-1').replace('Saldo inicial (USD): 100.00', 'Saldo inicial (USD): '), encoding='latin-1')
    r = auditor.revisar(ruta)
    assert r['saldos']['inicial'] is None
    assert r['estado'] == 'requiere revisión'


@pytest.mark.parametrize('fallo', ['omision', 'duplicacion', 'moneda', 'descripcion', 'importe', 'direccion'])
def test_lectura_sin_excepcion_no_basta_si_el_lector_altera_datos(tmp_path, fallo):
    def lector_roto(ruta, banco):
        r = deepcopy(_leer_estado_cuenta(ruta, banco))
        if fallo == 'omision':
            r['notas_credito'] = []
        elif fallo == 'duplicacion':
            r['notas_credito'] *= 2
        elif fallo == 'moneda':
            r['moneda'] = 'GTQ'
        elif fallo == 'descripcion':
            r['notas_credito'][0]['descripcion'] = 'TEXTO CAMBIADO'
        elif fallo == 'importe':
            r['notas_credito'][0]['Monto'] = 51
        else:
            r['notas_debito'].extend(r['notas_credito'])
            r['notas_credito'] = []
        return r

    assert auditor.revisar(bi(tmp_path), lector=lector_roto)['estado'] == 'requiere revisión'


def test_saldo_roto_se_detecta_aunque_el_lector_cargue_todo(tmp_path):
    ruta = bi(tmp_path, movimientos=['10-11-2026,NC,ABONO,1,,50.00,151.00'])
    r = auditor.revisar(ruta)
    assert r['estado'] == 'requiere revisión'
    assert r['saldos']['errores'][0]['fila'] == 5


def test_mes_indicado_prevalece_sobre_nombre_pero_no_oculta_diferencia_real(tmp_path):
    ruta = bi(tmp_path)
    r = auditor.revisar(ruta, mes='2026-10')
    assert r['estado'] == 'requiere revisión'
    assert r['origen_mes'] == 'indicado'


def test_banrural_recupera_coma_y_verifica_descripcion_y_saldo(tmp_path):
    ruta = tmp_path / 'BANRURAL NOVIEMBRE 26.csv'
    ruta.write_text('\n'.join([
        'Movimientos de la Cuenta', 'Del 01/11/2026 al 30/11/2026',
        'Cuenta: XXXX1234-Monetario-EJEMPLO-GTQ',
        'Fecha,Oficina,Descripción,Referencia,Secuencial,Cheque Propio / Local / Efectivo,Débito (-),Crédito (+),Saldo Contable,Saldo Disponible',
        '01/11/2026,1,ABONO,10,10,EFECTIVO,0,50,150,150',
        '02/11/2026,1,ALIMENTO, especie pequeña,11,11,EFECTIVO,0,20,170,170',
        '', 'Confidencial',
    ]), encoding='latin-1')
    r = auditor.revisar(ruta)
    assert r['estado'] == 'aprobado'
    assert r['fuente']['filas_reparadas'] == [6]
    assert r['lector']['advertencias']
    assert r['saldos']['inicial'] == 100
    assert r['comparacion_movimientos']['faltantes'] == 0


def test_copias_identicas_se_identifican_sin_sumarlas(tmp_path):
    ruta = bi(tmp_path)
    copia = tmp_path / 'BI DOLARES NOVIEMBRE 26 (1).csv'
    copia.write_bytes(ruta.read_bytes())
    lote = auditor.revisar_lote([ruta, copia])
    assert lote['aprobado']
    assert lote['archivos'][1]['duplicado_de'] == str(ruta)


def test_formato_sin_cobertura_y_lote_vacio_no_se_aprueban(tmp_path):
    ruta = tmp_path / 'BAC NOVIEMBRE 26.xls'
    ruta.write_bytes(b'formato sin cobertura independiente')
    r = auditor.revisar(ruta)
    assert r['estado'] == 'no compatible'
    assert not auditor.revisar_lote([ruta])['aprobado']
    assert not auditor.revisar_lote([])['aprobado']


def test_cli_emite_informe_y_rechaza_sobrescribir_original(tmp_path):
    ruta = bi(tmp_path, periodo='01/12/2026 al 31/12/2026', movimientos=[])
    informe = tmp_path / 'informe.json'
    antes = ruta.read_bytes()
    r = subprocess.run([sys.executable, str(SCRIPT), str(ruta), '--salida', str(informe)], capture_output=True, text=True)
    assert r.returncode == 1
    assert not json.loads(informe.read_text())['aprobado']
    r = subprocess.run([sys.executable, str(SCRIPT), str(ruta), '--salida', str(ruta)], capture_output=True, text=True)
    assert r.returncode == 2
    assert ruta.read_bytes() == antes
