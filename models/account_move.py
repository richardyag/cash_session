from odoo import api, fields, models, _
from odoo.exceptions import UserError


WRITEOFF_REASONS = [
    ('ganancia', 'Ganancia'),
    ('perdida', 'Pérdida'),
    ('descuento', 'Descuento'),
    ('donacion', 'Donación'),
]

# Campo de res.company (Ajustes → Contabilidad → "Dar por cancelada") donde
# está configurada la cuenta a usar para cada motivo. Configurable por el
# cliente sin tocar código — ver res_company.py / res_config_settings.py.
WRITEOFF_ACCOUNT_FIELDS = {
    'ganancia': 'cash_difference_income_account_id',
    'perdida': 'cash_difference_account_id',
    'descuento': 'writeoff_discount_account_id',
    'donacion': 'writeoff_donation_account_id',
}

WRITEOFF_REASON_LABELS = dict(WRITEOFF_REASONS)


class AccountMove(models.Model):
    _inherit = 'account.move'

    @api.model
    def resolve_writeoff_account(self, reason, company):
        """Busca la cuenta del motivo elegido para una compañía, configurada
        en Ajustes → Contabilidad → "Dar por cancelada". Se usa tanto desde
        la factura (self.company_id) como desde el wizard de pago
        (company_id del pago), por eso recibe la compañía como parámetro."""
        account = getattr(company, WRITEOFF_ACCOUNT_FIELDS[reason])
        if not account:
            raise UserError(_(
                'No hay ninguna cuenta configurada para el motivo "%(reason)s" '
                'en %(company)s. Configurala en Ajustes → Contabilidad → '
                '"Dar por cancelada".',
                reason=WRITEOFF_REASON_LABELS[reason], company=company.name,
            ))
        return account

    def _get_writeoff_account(self, reason):
        self.ensure_one()
        return self.resolve_writeoff_account(reason, self.company_id)

    def action_writeoff_residual(self, reason, note=None):
        """Cierra el saldo pendiente de este comprobante contra la cuenta del
        motivo elegido (Ganancia/Pérdida/Descuento/Donación). Siempre una
        decisión manual — nunca se llama sola a partir de ningún monto.

        Se implementa generando un account.payment de $0 a través del
        asistente nativo de Odoo (account.payment.register), usando sus
        campos de "diferencia de pago" (ocultos en la pantalla en esta
        instalación, pero funcionales) para que la cancelación quede
        registrada como un pago real — no como un asiento contable suelto —
        y así aparezca correctamente en el seguimiento de la sesión de caja
        (que solo rastrea account.payment, ver cash_session._compute_session_payments)."""
        self.ensure_one()
        if self.currency_id.is_zero(self.amount_residual):
            return

        writeoff_account = self._get_writeoff_account(reason)
        label = note or _('Cancelación de diferencia — %s', self.name)

        wiz = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=self.ids,
        ).create({
            'amount': 0.0,
            'payment_difference_handling': 'reconcile',
            'writeoff_account_id': writeoff_account.id,
            'writeoff_label': label,
        })
        wiz.action_create_payments()

    def action_open_payment_group(self):
        """Abre el formulario de Recibo (account.payment.group) pre-cargando
        las líneas pendientes de la factura. Permite registrar múltiples medios
        de pago en un solo recibo."""
        self.ensure_one()

        if self.payment_state == 'paid':
            raise UserError(_('Esta factura ya está pagada completamente.'))

        to_pay_lines = self.line_ids.filtered(
            lambda l: l.account_id.account_type in ('asset_receivable', 'liability_payable')
                      and not l.reconciled
        )
        if not to_pay_lines:
            raise UserError(_('No hay saldo pendiente en esta factura.'))

        is_inbound = self.move_type in ('out_invoice', 'out_receipt')
        pg = self.env['account.payment.group'].with_company(self.company_id).create({
            'company_id':    self.company_id.id,
            'partner_id':    self.partner_id.commercial_partner_id.id,
            'partner_type':  'customer' if is_inbound else 'supplier',
            'payment_type':  'inbound'  if is_inbound else 'outbound',
            'payment_date':  fields.Date.context_today(self),
            'to_pay_move_line_ids': [(4, l.id) for l in to_pay_lines],
        })

        return {
            'name':      _('Recibo'),
            'type':      'ir.actions.act_window',
            'res_model': 'account.payment.group',
            'view_mode': 'form',
            'res_id':    pg.id,
            'views':     [(False, 'form')],
            'target':    'current',
        }

    def action_open_writeoff_wizard(self):
        """Abre el asistente para dar por cancelado el saldo pendiente de este
        comprobante (centavos de diferencia, descuentos, donaciones, etc.),
        sin importar con qué medio se cobró. La decisión de cerrarlo o no es
        siempre manual: no hay ningún monto a partir del cual esto se aplique
        solo."""
        self.ensure_one()
        if self.currency_id.is_zero(self.amount_residual):
            raise UserError(_('Este comprobante no tiene saldo pendiente.'))
        return {
            'name': _('Dar por cancelada'),
            'type': 'ir.actions.act_window',
            'res_model': 'account.move.writeoff',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_move_id': self.id},
        }
