from odoo import _, fields, models
from odoo.exceptions import UserError

from .account_move import WRITEOFF_REASONS


class AccountPaymentGroup(models.Model):
    """El 'Recibo' / Orden de pago (yaguven_payment_group) es lo que en los
    hechos abre el botón "Registrar Pago" de las facturas en este sistema
    (ver account_move.action_open_payment_group). El asistente nativo
    account.payment.register NO se usa acá, por eso el checkbox de dar por
    cancelada hay que agregarlo en este modelo, no solo en aquel."""
    _inherit = 'account.payment.group'

    writeoff_the_difference = fields.Boolean(
        string='Dar por cancelada la diferencia',
        help='Si después de este recibo queda un saldo pendiente (de más o '
             'de menos) en los comprobantes tildados, lo cierra contra la '
             'cuenta del motivo elegido en vez de dejarlo abierto. Es una '
             'decisión manual: no se aplica solo por ningún monto. También '
             'permite confirmar el recibo sin cargar ningún medio de pago, '
             'si lo que se quiere es perdonar el saldo entero.',
    )
    writeoff_reason = fields.Selection(
        WRITEOFF_REASONS, string='Motivo de la diferencia',
    )

    def action_post(self):
        pure_writeoff = self.filtered(lambda g: g.writeoff_the_difference and not g.payment_ids)
        for group in pure_writeoff:
            if group.state != 'draft':
                raise UserError(_('Sólo se pueden confirmar grupos en borrador.'))
            if not group.writeoff_reason:
                raise UserError(_('Elegí el motivo de la diferencia.'))
            moves = group.to_pay_move_line_ids.mapped('move_id')
            if not moves:
                raise UserError(_('No hay comprobantes para cancelar.'))
            name = group._get_next_sequence_number()
            if not name:
                raise UserError(_(
                    'No se pudo obtener el próximo número. '
                    'Verificá que el talonario tenga una secuencia asignada.'
                ))
            for move in moves:
                move.action_writeoff_residual(group.writeoff_reason, group.communication)
            group.write({'name': name, 'state': 'posted'})

        rest = self - pure_writeoff
        res = super(AccountPaymentGroup, rest).action_post() if rest else True

        for group in rest:
            if group.writeoff_the_difference and group.writeoff_reason:
                moves = group.to_pay_move_line_ids.mapped('move_id')
                for move in moves:
                    move.action_writeoff_residual(group.writeoff_reason, group.communication)
        return res
