from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .account_move import WRITEOFF_REASONS


CARD_BRANDS = [
    ('visa', 'Visa'),
    ('master', 'Mastercard'),
    ('cabal', 'Cabal'),
    ('amex', 'American Express'),
    ('naranja', 'Naranja X'),
    ('other', 'Otra'),
]


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    transfer_reference = fields.Char(
        string='N° comprobante de transferencia',
        help='Número de comprobante de la transferencia bancaria (CoelSA u '
             'otro identificador del banco). El cajero lo carga al confirmar '
             'el pago. Aparece en la minuta de rendición.',
    )
    card_brand = fields.Selection(
        CARD_BRANDS,
        string='Red de tarjeta',
        help='Marca/red de la tarjeta. Solo aplica cuando el diario es tipo tarjeta. '
             'Aparece en el detalle de la minuta de rendición.',
    )
    is_cash_withdrawal = fields.Boolean(
        string='Es movimiento de caja', default=False, copy=False,
        help='Marca los pagos generados por un movimiento de caja (cash.withdrawal). '
             'Quedan exentos del bloqueo de pagos a proveedores de la caja.',
    )
    is_cash_transfer = fields.Boolean(
        string='Es transferencia entre cajas', default=False, copy=False,
        help='Marca los pagos de una transferencia entre cajas o de rendición a '
             'caja central. Quedan exentos del candado (no exigen sesión propia '
             'del usuario que los genera).',
    )

    @api.constrains('journal_id', 'payment_type', 'state')
    def _check_cash_session_outbound(self):
        """Si el journal pertenece a una caja con allow_payments_out=False,
        no se puede crear/postear un payment outbound (pago a proveedor) desde acá.
        Los movimientos de caja (retiros/transferencias) están exentos: tienen su
        propia pantalla y control de acceso."""
        for p in self:
            if p.payment_type != 'outbound':
                continue
            if p.is_cash_withdrawal or p.is_cash_transfer:
                continue
            if not p.journal_id:
                continue
            register = self.env['cash.register'].search([
                ('journal_ids', 'in', p.journal_id.id),
                ('company_id', '=', p.company_id.id),
                ('active', '=', True),
            ], limit=1)
            if register and not register.allow_payments_out:
                raise UserError(_(
                    'La caja "%(c)s" NO autoriza pagos a proveedores. '
                    'No se puede registrar la OP "%(p)s" en el journal "%(j)s".',
                    c=register.display_name,
                    p=p.display_name,
                    j=p.journal_id.display_name,
                ))


class AccountBankStatement(models.Model):
    _inherit = 'account.bank.statement'

    cash_session_id = fields.Many2one(
        'cash.session', string='Sesión de caja',
        ondelete='set null', copy=False,
    )


class AccountPaymentRegister(models.TransientModel):
    """El wizard que se abre al pagar una factura. Agregamos los campos
    de N° comprobante de transferencia y red de tarjeta."""
    _inherit = 'account.payment.register'

    transfer_reference = fields.Char(
        string='N° comprobante de transferencia',
        help='Número de comprobante de la transferencia bancaria (CoelSA u '
             'otro identificador del banco).',
    )
    card_brand = fields.Selection(
        CARD_BRANDS,
        string='Red de tarjeta',
    )
    writeoff_the_difference = fields.Boolean(
        string='Dar por cancelada la diferencia',
        help='Si después de este pago queda un saldo pendiente (de más o de '
             'menos), lo cierra contra la cuenta del motivo elegido en vez de '
             'dejarlo abierto. Es una decisión manual: no se aplica solo por '
             'ningún monto.',
    )
    writeoff_reason = fields.Selection(
        WRITEOFF_REASONS, string='Motivo de la diferencia',
    )

    def _create_payment_vals_from_wizard(self, batch_result):
        vals = super()._create_payment_vals_from_wizard(batch_result)
        if self.transfer_reference:
            vals['transfer_reference'] = self.transfer_reference
        if self.card_brand:
            vals['card_brand'] = self.card_brand
        return vals

    def _create_payment_vals_from_batch(self, batch_result):
        vals = super()._create_payment_vals_from_batch(batch_result)
        if self.transfer_reference:
            vals['transfer_reference'] = self.transfer_reference
        if self.card_brand:
            vals['card_brand'] = self.card_brand
        return vals

    @api.onchange('writeoff_the_difference')
    def _onchange_writeoff_the_difference(self):
        if self.writeoff_the_difference and not self.writeoff_reason:
            self.writeoff_reason = 'ganancia' if self.payment_difference < 0 else 'perdida'

    def action_create_payments(self):
        # Se setean los campos nativos de "diferencia de pago" (ocultos en
        # esta instalación, pero funcionales) ANTES de crear el pago, para
        # que la cancelación quede en el mismo movimiento que el pago real
        # — no como un segundo pago ni un asiento suelto.
        if self.writeoff_the_difference:
            if not self.writeoff_reason:
                raise UserError(_('Elegí el motivo de la diferencia.'))
            account = self.env['account.move'].resolve_writeoff_account(
                self.writeoff_reason, self.company_id)
            self.payment_difference_handling = 'reconcile'
            self.writeoff_account_id = account.id
            if not self.writeoff_label:
                self.writeoff_label = _('Cancelación de diferencia (%s)', dict(WRITEOFF_REASONS)[self.writeoff_reason])
        return super().action_create_payments()
