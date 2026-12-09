# Imputación parcial de pagos — ajuste multimoneda

Módulo puente sobre el módulo OCA **`account_payment_widget_amount`** (repo
`OCA/account-payment`, rama 17.0).

## Para qué

El módulo OCA agrega al recuadro de "Créditos pendientes" de una factura un campo
para elegir **cuánto** del adelanto se imputa, en lugar de imputar siempre el
mínimo entre el crédito y el saldo. Es lo que necesita el negocio: un cliente
adelanta USD 100.000 y después decide cómo repartirlos entre varias facturas.

Pero el módulo OCA corrige el **resultado** de la conciliación y al hacerlo mezcla
unidades: compara el importe tecleado (en la moneda del comprobante) contra el
importe del parcial (en la moneda de la compañía). Con la compañía en dólares y un
comprobante en pesos el resultado es incorrecto, y además un importe negativo
infla la deuda en lugar de reducirla.

| Escenario | Sin este módulo | Con este módulo |
|---|---|---|
| Factura de 40.000 pesos, se teclea 20.000 | Queda en **39.004,98 pesos** y **0,00** de saldo contable | Queda en 20.000 pesos y 497,51 de saldo contable |
| Se teclea un importe negativo | Infla factura y adelanto | Se rechaza con un mensaje |
| Todo en la moneda de la compañía | Correcto | Correcto (sin cambios) |
| Campo vacío | Estándar de Odoo | Estándar de Odoo (sin cambios) |

## Cómo funciona

En lugar de corregir el resultado, se **recorta la entrada**: antes de conciliar se
limita el saldo disponible de la línea elegida al importe pedido —recortando a la
vez el saldo en moneda de la compañía y el de la moneda de la línea, en
proporción— y después el core calcula el parcial y la diferencia de cambio como lo
hace siempre.

Para que la lógica del módulo OCA quede inerte, se retira `paid_amount` del
contexto antes de llamar al `super()`. El módulo OCA no se modifica.

Dos ganchos, los dos en Python:

- `account.move.js_assign_outstanding_line`: valida el importe, lo compara con lo
  disponible y pasa el recorte por contexto.
- `account.move.line._prepare_reconciliation_amls`: aplica el recorte sobre el
  saldo de la línea elegida.

## Instalación

- Depende de `account_payment_widget_amount`, que vive en el repo
  `OCA/account-payment` (rama 17.0). Ese repo tiene que estar en el `addons_path`.
- Es `auto_install`: si el módulo OCA está instalado, este se instala solo. La
  intención es que no exista una base con el módulo OCA sin esta corrección.

## Pruebas

`account_payment_widget_amount_uy/tests/` — 8 casos: parcial en moneda de la
compañía, parcial con el comprobante en otra moneda, parcial con comprobante y
adelanto en moneda extranjera, el caso de tipo de cambio alto (peso/dólar),
importe negativo, importe mayor al disponible, campo vacío y reversión del
parcial.

```sh
odoo-bin -d <base> -u account_payment_widget_amount_uy \
  --test-enable --test-tags /account_payment_widget_amount_uy --stop-after-init
```

Control negativo verificado: desactivando el gancho, fallan los tres casos que
cubren el defecto (tipo de cambio alto, ambas puntas en moneda extranjera e
importe negativo).

## Pendiente

La migración a la 19.0 implica portar también el módulo OCA: no existe en esa
rama, y su JavaScript usa jQuery, que en la 19 ya no se carga en
`web.assets_backend`. Los ganchos de Python de este módulo son iguales en 17, 18 y 19.
