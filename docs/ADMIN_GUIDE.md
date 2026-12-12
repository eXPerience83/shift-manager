# Guía rápida de administración

Esta guía se usa en la validación del MVP con cuentas y datos ficticios.

## Cuentas, tiendas y permisos

- El superadministrador crea organizaciones y tiendas, configura la zona horaria al crear cada tienda y gestiona las categorías compartidas. Asigna los roles de administrador de tienda y coordinador a identidades existentes, tienda por tienda.
- Activa una categoría en el catálogo de la organización antes de añadir una tienda. Si ya hay tiendas, activa otra categoría antes de desactivar la última. Para reparar un catálogo anterior sin categorías activas, activa una desde el mismo catálogo. Las etiquetas históricas se conservan.
- El administrador de tienda crea cuentas de comercial y retira sus permisos desde **Gestionar comerciales** en su tienda. Coordina el cierre o la transferencia de las atenciones activas antes de retirar un permiso. Para aprovisionar identidades administrativas y para altas o restablecimientos del segundo factor, utiliza el procedimiento de terminal privada. [Contenedores y aprovisionamiento](CONTAINERS.md#staff-accounts-and-second-factors).
- El coordinador consulta las colas y la operativa diaria de las tiendas asignadas. La administración y la coordinación por sí solas no conceden permisos de comercial. Usa una cuenta individual por persona y verifica las asignaciones al cambiar de puesto.

## Configuración y supervisión

- El superadministrador configura la visibilidad de los campos por organización y puede restringir las exportaciones personales por organización, tienda o usuario. El motivo se registra siempre al finalizar. Si se oculta después del cierre, se excluye del detalle, búsquedas, filtros, agrupaciones y exportaciones. Los totales autorizados se mantienen sin desglose de motivo. Prevalece cualquier restricción aplicable. La consulta en pantalla conserva sus permisos.
- **Operativa diaria** muestra las cifras para el ámbito autorizado y el día local de la tienda. Cuenta una visita en su cierre definitivo y cada intervención cuando termina. El administrador de tienda puede consultar los recuentos de la agenda de su tienda por comercial y día.
- En **Diagnóstico de la cola**, cuando está habilitado, puedes registrar cambios de conexión de la pestaña, revisar el contenido y descargarlo manualmente. Remite el archivo únicamente por el canal técnico autorizado.

## Privacidad y recuperación

- Remite las solicitudes de derechos al responsable designado. El operador autorizado tramita el acceso, la rectificación, la restricción o la supresión mediante el flujo restringido en una terminal privada. [Operaciones de privacidad](VISIT_PRIVACY.md#restricted-rights-operations).
- La retención de datos de atención se configura por organización y se calcula desde el cierre definitivo en el calendario local. La fecha de seguimiento no prolonga ese periodo. El trabajo diario de caducidad queda desactivado durante esta validación.
- Los ensayos de copia cifrada, restauración aislada, aplicación del diario de privacidad y vuelta a la versión anterior siguen los procedimientos operativos. [Recuperación y diario de privacidad](VISIT_PRIVACY.md#journal-and-isolated-restore) · [Prueba del piloto](TEST_DEPLOYMENT.md).


### Reassign a commercial account

In the source store's Administrative roles page, select the commercial account
to reassign. A platform administrator needs a recent MFA sign-in. Resolve
active visits and pending follow-ups before confirming the destination. If the
protected records are unavailable, retry after restoring their availability.
Resolve hidden or restricted work through the existing authorized workflow.
Ordinary records whose retention period has elapsed no longer block a move.
Restricted or blocked records with a pending follow-up still need authorized
resolution. An older
backup that still contains unresolved work in the previous store cannot be
admitted with the new assignment. Select an approved compatible backup or
resolve the discrepancy through the recovery procedure before retrying.

The move replaces the commercial grant, records both grant changes and revokes
the user's current sessions and trusted devices. Explicit administrative
grants and existing visit records are preserved. The commercial grant no longer
gives access to the former queue, agenda, history or exports.
