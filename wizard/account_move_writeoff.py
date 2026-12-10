from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AccountMoveWriteoff(models.TransientModel):
    _name = 'account.move.writeoff'
    _description = 'Dar por cancelada una factura con saldo pendiente'

    # Nombre de la cuenta a usar por motivo. Se busca por nombre + compañía en
    # vez de guardar el id, para no atarse a un id que difiere entre bases
    # (TEST/PROD) ni entre compañías (Comercial / S.A.).
    ACCOUNT_NAMES = {
        'ganancia': 'Diferencia de caja - Ganancia',
        'perdida': 'Diferencia de caja - Pérdida',
        'descuento': 'Descuento por pronto pago - Pérdida',
        'donacion': 'Donaciones otorgadas',
    }

    move_id = fields.Many2one('account.move', required=True, readonly=True)
    company_id = fields.Many2one(related='move_id.company_id')
    currency_id = fields.Many2one(related='move_id.currency_id')
    partner_id = fields.Many2one(related='move_id.partner_id')
    amount_residual = fields.Monetary(related='move_id.amount_residual', readonly=True)
    reason = fields.Selection([
        ('ganancia', 'Ganancia'),
        ('perdida', 'Pérdida'),
        ('descuento', 'Descuento'),
        ('donacion', 'Donación'),
    ], required=True, string='Motivo',
        help='Elegí por qué se cancela el saldo pendiente. Define contra qué '
             'cuenta se asienta la diferencia.')
    note = fields.Char(string='Observación', help='Se guarda como etiqueta del apunte contable.')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        move_id = self.env.context.get('default_move_id')
        if move_id:
            move = self.env['account.move'].browse(move_id)
            open_lines = move.line_ids.filtered(
                lambda l: l.account_id.account_type in ('asset_receivable', 'liability_payable')
                          and not l.reconciled
            )
            balance = sum(open_lines.mapped('balance'))
            res.setdefault('reason', 'ganancia' if balance < 0 else 'perdida')
        return res

    def _get_writeoff_account(self):
        self.ensure_one()
        name = self.ACCOUNT_NAMES[self.reason]
        account = self.env['account.account'].search([
            ('name', '=', name),
            ('company_ids', 'in', self.move_id.company_id.id),
        ], limit=1)
        if not account:
            raise UserError(_(
                'No existe la cuenta "%(name)s" para la compañía %(company)s. '
                'Hay que crearla antes de poder usar este motivo.',
                name=name, company=self.move_id.company_id.name,
            ))
        return account

    def action_confirm(self):
        self.ensure_one()
        move = self.move_id
        if move.state != 'posted':
            raise UserError(_('El comprobante no está confirmado.'))
        if move.currency_id.is_zero(move.amount_residual):
            raise UserError(_('Este comprobante no tiene saldo pendiente.'))

        open_lines = move.line_ids.filtered(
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
        writeoff_account = self._get_writeoff_account()
        balance = sum(open_lines.mapped('balance'))
        amount = abs(balance)
        if move.currency_id.is_zero(amount):
            raise UserError(_('Este comprobante no tiene saldo pendiente.'))
        label = self.note or _('Cancelación de diferencia — %s', move.name)

        if balance > 0:
            # Saldo deudor (nos deben cobrar): se cierra con un credito en la
            # cuenta corriente y un debito en la cuenta del motivo elegido.
            open_line_vals = {'debit': 0.0, 'credit': amount}
            writeoff_line_vals = {'debit': amount, 'credit': 0.0}
        else:
            # Saldo acreedor (le debemos a el/ella): al reves.
            open_line_vals = {'debit': amount, 'credit': 0.0}
            writeoff_line_vals = {'debit': 0.0, 'credit': amount}

        journal = self.env['account.journal'].search([
            ('type', '=', 'general'), ('company_id', '=', move.company_id.id),
        ], limit=1)
        if not journal:
            raise UserError(_('No encontré un diario de "Operaciones varias" (MISC) para %s.', move.company_id.name))

        writeoff_move = self.env['account.move'].create({
            'move_type': 'entry',
            'journal_id': journal.id,
            'company_id': move.company_id.id,
            'ref': label,
            'line_ids': [
                (0, 0, dict(open_line_vals, account_id=open_account.id, partner_id=move.partner_id.id, name=label)),
                (0, 0, dict(writeoff_line_vals, account_id=writeoff_account.id, partner_id=move.partner_id.id, name=label)),
            ],
        })
        writeoff_move.action_post()

        new_line = writeoff_move.line_ids.filtered(lambda l: l.account_id == open_account)
        (open_lines + new_line).reconcile()

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Comprobante cancelado'),
                'message': _('%(move)s quedó sin saldo pendiente.', move=move.name),
                'type': 'success',
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
