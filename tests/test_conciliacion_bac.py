from decimal import Decimal
from pathlib import Path

import pytest

from conciliador import analytics, operations as main


def crear_estado_bac(
    ruta, movimientos=None, saldo_libros="125.00", fecha_cabecera="30/06/2026"
):
    if movimientos is None:
        movimientos = [
            "01/06/2026, 437706449, DP, DEPOSITO EN EFECTIVO, 0.00, 50.00, 150.00",
            "02/06/2026, 900477799, MD, TF:ACH PERSONAS, 20.00, 0.00, 130.00",
            "03/06/2026, 1466, CK, PAGO CHEQUE 1466, 5.00, 0.00, 125.00",
            "04/06/2026, ERROR, DP, FILA INVALIDA, malo, 0.00, 125.00",
        ]
    contenido = "\n".join([
        "Número de Clientes, Nombre, Producto, Moneda, Saldo Inicial, Saldo en Libros, Retenidos y Diferidos, Saldo Disponible, Fecha",
        f"2755, BENISA S.A., 900016874, QTZ, 100.00, {saldo_libros}, 0.00, {saldo_libros}, {fecha_cabecera}",
        "",
        "Detalle de Estado Bancario",
        "Fecha de Transacción, Referencia de Transacción, Código de Transacción, Descripción de Transacción, Débito de Transacción, Crédito de Transacción, Balance de Transacción",
        *movimientos,
    ])
    Path(ruta).write_bytes(contenido.encode("latin-1"))


def test_lector_bac_clasifica_movimientos_y_metadatos(tmp_path):
    archivo = tmp_path / "bac.csv"
    crear_estado_bac(archivo)

    estado = analytics._leer_csv_bac(archivo)

    assert estado["cuenta_numero"] == "900016874"
    assert estado["cuenta_nombre"] == "BENISA S.A."
    assert estado["fecha_inicio"] == "2026-06-01"
    assert estado["fecha_fin"] == "2026-06-30"
    assert estado["moneda"] == "GTQ"
    assert estado["saldo_inicial"] == Decimal("100.00")
    assert estado["saldo_final"] == Decimal("125.00")
    assert estado["depositos"][0]["Monto"] == Decimal("50.00")
    assert estado["notas_debito"][0]["Monto"] == Decimal("20.00")
    assert estado["cheques"].iloc[0]["Num_cheque"] == "1466"
    assert estado["filas_invalidas"][0]["numero"] == "ERROR"
    assert estado["filas_invalidas"][0]["detalle"] == (
        "Monto inválido o igual a cero"
    )


def test_cuenta_acepta_formato_bac(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cuenta_id = main.crear_cuenta_bancaria("BAC", "Operativa", "90-001687-4", "BAC")
    archivo = tmp_path / "bac.csv"
    crear_estado_bac(archivo)

    resultado = main.obtener_conciliacion(cuenta_id, archivo, "2026-06-30")

    assert resultado["estado_cuenta"]["numero"] == "900016874"
    assert resultado["resumen"]["diferencias_depositos"]["cantidad"] == 1
    assert resultado["resumen"]["notas_debito_no_ingresadas"]["cantidad"] == 1


def test_conciliacion_bac_incluye_todo_el_mes_y_usa_balance_de_movimientos(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    cuenta_id = main.crear_cuenta_bancaria(
        "BAC", "Operativa", "90-001687-4", "BAC"
    )
    main.registrar_deposito_datos(
        "10.00", "Depósito anterior al primer movimiento bancario",
        fecha="2026-06-01", numero="LOCAL-1", cuenta_id=cuenta_id,
    )
    archivo = tmp_path / "bac.csv"
    crear_estado_bac(
        archivo,
        movimientos=[
            "10/06/2026, 437706449, DP, DEPOSITO EN EFECTIVO, 0.00, 50.00, 150.00",
        ],
        saldo_libros="999.00",
    )

    resultado = main.obtener_conciliacion(cuenta_id, archivo, "2026-06-30")

    assert resultado["estado_cuenta"]["fecha_inicio"] == "2026-06-01"
    assert resultado["estado_cuenta"]["saldo_final"] == Decimal("150.00")
    assert [fila["num"] for fila in resultado["depositos_no_ingresados"]] == [
        "LOCAL-1"
    ]


@pytest.mark.parametrize(
    "fecha_movimiento, fecha_cabecera, inicio, fin",
    [
        ("10/10/2026", "30/11/2026", "2026-10-01", "2026-10-31"),
        ("10/12/2026", "31/01/2027", "2026-12-01", "2026-12-31"),
        ("10/02/2024", "31/03/2024", "2024-02-01", "2024-02-29"),
        ("10/02/2026", "", "2026-02-01", "2026-02-28"),
        ("10/06/2026", "15/06/2026", "2026-06-01", "2026-06-15"),
    ],
)
def test_periodo_bac_se_basa_en_movimientos_si_cabecera_es_de_otro_mes(
    tmp_path, fecha_movimiento, fecha_cabecera, inicio, fin
):
    archivo = tmp_path / "bac.csv"
    crear_estado_bac(
        archivo,
        movimientos=[f"{fecha_movimiento}, 1, DP, DEPOSITO, 0.00, 50.00, 150.00"],
        fecha_cabecera=fecha_cabecera,
    )

    estado = analytics._leer_csv_bac(archivo)

    assert estado["fecha_inicio"] == inicio
    assert estado["fecha_fin"] == fin


def test_periodo_bac_sin_movimientos_conserva_fecha_de_cabecera(tmp_path):
    archivo = tmp_path / "bac.csv"
    crear_estado_bac(archivo, movimientos=[], fecha_cabecera="30/11/2026")

    estado = analytics._leer_csv_bac(archivo)

    assert estado["fecha_inicio"] == "2026-11-01"
    assert estado["fecha_fin"] == "2026-11-30"


@pytest.mark.parametrize("credito", ["50.00", "malo", "0.00"])
def test_periodo_bac_rechaza_movimientos_de_varios_meses(tmp_path, credito):
    archivo = tmp_path / "bac.csv"
    crear_estado_bac(
        archivo,
        movimientos=[
            "10/10/2026, 1, DP, DEPOSITO, 0.00, 50.00, 150.00",
            f"10/11/2026, 2, DP, OTRO MES, 0.00, {credito}, 200.00",
        ],
        fecha_cabecera="30/11/2026",
    )

    with pytest.raises(main.ErrorOperacion, match="movimientos de varios meses"):
        analytics._leer_csv_bac(archivo)


def test_conciliacion_bac_octubre_con_cabecera_de_noviembre(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cuenta_id = main.crear_cuenta_bancaria("BAC", "Operativa", "900016874", "BAC")
    main.registrar_deposito_datos(
        "50.00", "DEPOSITO", fecha="2026-10-10", numero="1", cuenta_id=cuenta_id
    )
    archivo = tmp_path / "bac.csv"
    crear_estado_bac(
        archivo,
        movimientos=["10/10/2026, 1, DP, DEPOSITO, 0.00, 50.00, 150.00"],
        fecha_cabecera="30/11/2026",
    )

    resultado = main.obtener_conciliacion(cuenta_id, archivo, "2026-10-31")

    assert resultado["estado_cuenta"]["fecha_inicio"] == "2026-10-01"
    assert resultado["estado_cuenta"]["fecha_fin"] == "2026-10-31"
    assert resultado["estado_cuenta"]["saldo_final"] == Decimal("150.00")
    assert resultado["depositos_no_ingresados"] == []
    assert resultado["diferencias_depositos"] == []
    with pytest.raises(main.ErrorOperacion, match="seleccionaste un corte al 2026-11-30"):
        main.obtener_conciliacion(cuenta_id, archivo, "2026-11-30")
