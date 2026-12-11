from odoo import api, fields, models, _
from odoo.exceptions import UserError

from odoo.addons.cash_session.models.account_move import WRITEOFF_REASONS


class AccountMoveWriteoff(models.TransientModel):
    _name = 'account.move.writeoff'
    _description = 'Dar por cancelada una factura con saldo pendiente'

    move_id = fields.Many2one('account.move', required=True, readonly=True)
    company_id = fields.Many2one(related='move_id.company_id')
    currency_id = fields.Many2one(related='move_id.currency_id')
    partner_id = fields.Many2one(related='move_id.partner_id')
    amount_residual = fields.Monetary(related='move_id.amount_residual', readonly=True)
    reason = fields.Selection(WRITEOFF_REASONS, required=True, string='Motivo',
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

    def action_confirm(self):
        self.ensure_one()
        if self.move_id.state != 'posted':
            raise UserError(_('El comprobante no está confirmado.'))
        if self.currency_id.is_zero(self.amount_residual):
            raise UserError(_('Este comprobante no tiene saldo pendiente.'))

        self.move_id.action_writeoff_residual(self.reason, self.note)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Comprobante cancelado'),
                'message': _('%(move)s quedó sin saldo pendiente.', move=self.move_id.name),
                'type': 'success',
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
