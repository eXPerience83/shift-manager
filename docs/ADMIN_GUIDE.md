# Guía rápida de administración

Esta guía se usa en la validación del MVP con cuentas y datos ficticios.

## Cuentas, tiendas y permisos

- El superadministrador crea organizaciones y tiendas, configura la zona horaria al crear cada tienda y gestiona las categorías compartidas. Asigna los roles de administrador de tienda y coordinador a identidades existentes, tienda por tienda.
- Activa una categoría en el catálogo de la organización antes de añadir una tienda. Si ya hay tiendas, activa otra categoría antes de desactivar la última. Para reparar un catálogo anterior sin categorías activas, activa una desde el mismo catálogo. Las etiquetas históricas se conservan.
- El administrador de tienda crea cuentas de comercial y retira sus permisos desde **Gestionar comerciales** en su tienda. Coordina el cierre o la transferencia de las atenciones activas antes de retirar un permiso. Para aprovisionar identidades administrativas y para altas o restablecimientos del segundo factor, utiliza el procedimiento de terminal privada. [Contenedores y aprovisionamiento](CONTAINERS.md#staff-accounts-and-second-factors).
- En **Seguimientos sin asignar**, el administrador de tienda puede elegir un comercial habilitado de esa tienda y marcar uno o varios seguimientos. Usa **Asignar los seguimientos seleccionados**. Las tareas independientes tienen su propio listado. La bandeja muestra referencias para asignar el trabajo. Los datos de contacto quedan protegidos.
- El coordinador consulta las colas y la operativa diaria de las tiendas asignadas. La administración y la coordinación por sí solas no conceden permisos de comercial. Usa una cuenta individual por persona y verifica las asignaciones al cambiar de puesto.

## Organización y supervisión

- En **Territorios**, el superadministrador puede agrupar tiendas de la organización y asignar coordinadores. Cada tienda pertenece como máximo a un territorio. Un coordinador puede tener varias asignaciones territoriales y permisos directos sobre tiendas.
- En **Coordinación de tiendas**, consulta los cierres por fecha local. Un permiso territorial da acceso a los agregados desde que coinciden la asignación del coordinador y la pertenencia de la tienda. El filtro por territorio aplica ese límite. Los permisos directos conservan el histórico autorizado. Los cambios de tienda mantienen cada cierre en el territorio de su fecha. **Sin territorio** indica una desvinculación registrada. **Territorio desconocido** indica que falta constancia histórica.
- En **Verificación de informes**, el superadministrador elige si se exige un código adicional para descargas y exportaciones o también para informes e historial. La verificación tiene una vigencia limitada. **Política de MFA para comerciales** regula el inicio de sesión. El acceso privilegiado siempre exige MFA. Para permitir de nuevo el acceso solo con contraseña a un comercial elegible, usa **Política de acceso individual**. La confirmación requiere un nuevo código de autenticación y revoca las sesiones y dispositivos de confianza.
- En **Identidad de la instancia** y **Identidad de la organización**, el superadministrador puede previsualizar, guardar o restablecer el nombre correspondiente. La identificación pública usa el nombre de la instancia.

- El superadministrador configura la visibilidad de los campos por organización y puede restringir las exportaciones personales por organización, tienda o usuario. El motivo se registra siempre al finalizar. Si se oculta después del cierre, se excluye del detalle, búsquedas, filtros, agrupaciones y exportaciones. Los totales autorizados se mantienen sin desglose de motivo. Prevalece cualquier restricción aplicable. La consulta en pantalla conserva sus permisos.
- **Informes** muestra las cifras para el ámbito autorizado y el día local de la tienda. Cuenta una visita en su cierre definitivo y cada intervención cuando termina. El administrador de tienda puede consultar los recuentos de la agenda de su tienda por comercial y día.
- En **Diagnóstico de la cola**, cuando está habilitado, puedes registrar cambios de conexión de la pestaña, revisar el contenido y descargarlo manualmente. Remite el archivo únicamente por el canal técnico autorizado.

## Privacidad y recuperación

- Remite las solicitudes de derechos al responsable designado. El operador autorizado tramita el acceso, la rectificación, la restricción o la supresión mediante el flujo restringido en una terminal privada. [Operaciones de privacidad](VISIT_PRIVACY.md#restricted-rights-operations).
- La retención de datos de atención se configura por organización y se calcula desde el cierre definitivo en el calendario local. Para una tarea independiente, el periodo empieza el día de creación en la tienda de origen. Reprogramar, reasignar o resolver la tarea mantiene la fecha de caducidad. El trabajo diario de caducidad queda desactivado durante esta validación.
- Los ensayos de copia cifrada, restauración aislada, aplicación del diario de privacidad y vuelta a la versión anterior siguen los procedimientos operativos. [Recuperación y diario de privacidad](VISIT_PRIVACY.md#journal-and-isolated-restore) · [Prueba del piloto](TEST_DEPLOYMENT.md).


### Reasignar un comercial

En **Roles administrativos** de la tienda de origen, el superadministrador
selecciona **Reasignar comercial** con verificación MFA reciente. Antes de
confirmar, comprueba el servicio activo y los seguimientos asignados. Los
pendientes sin titular permanecen en la tienda de origen. Para una retirada
urgente de acceso, los seguimientos se conservan en su bandeja de asignación.

Si hay registros restringidos, utiliza el procedimiento autorizado de privacidad.
Si una copia antigua contiene trabajo incompatible con la nueva asignación,
mantén la restauración aislada y revisa la discrepancia antes de admitirla.

El traslado registra los cambios de permiso, invalida sesiones y dispositivos
de confianza y conserva los permisos administrativos explícitos. Las visitas
anteriores permanecen en su tienda. La nueva asignación de comercial solo
permite operar en la tienda de destino.
