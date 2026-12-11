from odoo import fields, models, _
from odoo.exceptions import UserError


WRITEOFF_REASONS = [
    ('ganancia', 'Ganancia'),
    ('perdida', 'Pérdida'),
    ('descuento', 'Descuento'),
    ('donacion', 'Donación'),
]

# Nombre de la cuenta a usar por motivo. Se busca por nombre + compañía en
# vez de guardar el id, para no atarse a un id que difiere entre bases
# (TEST/PROD) ni entre compañías (Comercial / S.A.).
WRITEOFF_ACCOUNT_NAMES = {
    'ganancia': 'Diferencia de caja - Ganancia',
    'perdida': 'Diferencia de caja - Pérdida',
    'descuento': 'Descuento por pronto pago - Pérdida',
    'donacion': 'Donaciones otorgadas',
}


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _get_writeoff_account(self, reason):
        self.ensure_one()
        name = WRITEOFF_ACCOUNT_NAMES[reason]
        account = self.env['account.account'].search([
            ('name', '=', name),
            ('company_ids', 'in', self.company_id.id),
        ], limit=1)
        if not account:
            raise UserError(_(
                'No existe la cuenta "%(name)s" para la compañía %(company)s. '
                'Hay que crearla antes de poder usar este motivo.',
                name=name, company=self.company_id.name,
            ))
        return account

    def action_writeoff_residual(self, reason, note=None):
        """Cierra el saldo pendiente de este comprobante contra la cuenta del
        motivo elegido (Ganancia/Pérdida/Descuento/Donación). Siempre una
        decisión manual — nunca se llama sola a partir de ningún monto."""
        self.ensure_one()
        if self.currency_id.is_zero(self.amount_residual):
            return

        open_lines = self.line_ids.filtered(
            lambda l: l.account_id.account_type in ('asset_receivable', 'liability_payable')
                      and not l.reconciled
        )
        if not open_lines:
            raise UserError(_('No encontré ninguna línea de cuenta corriente abierta en este comprobante.'))

        # amount_residual es siempre una magnitud positiva (tanto en facturas
        # como en notas de credito) — el signo real de a quien le queda
        # debiendo esta plata esta en el balance (debito - credito) de la
        # propia linea abierta, no en amount_residual.
        open_account = open_lines[0].account_id
        writeoff_account = self._get_writeoff_account(reason)
        balance = sum(open_lines.mapped('balance'))
        amount = abs(balance)
        if self.currency_id.is_zero(amount):
            return
        label = note or _('Cancelación de diferencia — %s', self.name)

        if balance > 0:
            open_line_vals = {'debit': 0.0, 'credit': amount}
            writeoff_line_vals = {'debit': amount, 'credit': 0.0}
        else:
            open_line_vals = {'debit': amount, 'credit': 0.0}
            writeoff_line_vals = {'debit': 0.0, 'credit': amount}

        journal = self.env['account.journal'].search([
            ('type', '=', 'general'), ('company_id', '=', self.company_id.id),
        ], limit=1)
        if not journal:
            raise UserError(_('No encontré un diario de "Operaciones varias" (MISC) para %s.', self.company_id.name))

        writeoff_move = self.env['account.move'].create({
            'move_type': 'entry',
            'journal_id': journal.id,
            'company_id': self.company_id.id,
            'ref': label,
            'line_ids': [
                (0, 0, dict(open_line_vals, account_id=open_account.id, partner_id=self.partner_id.id, name=label)),
                (0, 0, dict(writeoff_line_vals, account_id=writeoff_account.id, partner_id=self.partner_id.id, name=label)),
            ],
        })
        writeoff_move.action_post()

        new_line = writeoff_move.line_ids.filtered(lambda l: l.account_id == open_account)
        (open_lines + new_line).reconcile()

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
