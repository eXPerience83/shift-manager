# Operational interface proposals · #7

The owner approved P01/P02 and the additional visual contract on 2026-12-13. All sixteen generic layouts below remain reference proposals pending detailed visual approval; they must be reconciled with the approved contract before implementation. Spanish reference copy uses fictional examples. Apply [authorization and privacy](ARCHITECTURE.md) before rendering each row, action or aggregate. Menu examples grant no new rights. Gate arrival names on C05, note search on C04 and optional features on their own approval. See [B01–B07](EXECUTION_PLAN.md).

| ES | EN |
|---|---|
| Turnos · Agenda · Pendientes · Informes | Queue · Agenda · Pending follow-ups · Reports |
| Gestión de turnos | Queue management |
| Llamar siguiente · Crear turno · Atender sin turno | Call next · Create ticket · Serve without ticket |
| Continuar atención · Transferir · Finalizar | Resume service · Transfer · Finish |
| Espera · Duración de atención | Wait · Service duration |

Reuse local CSS, server-rendered forms and lightweight scripts. Keep focus and dirty inputs stable during polling. Announce stale or disconnected state and recovery without replacing the form. Adapt rows to stacked labeled fields on narrow layouts. Give icon actions accessible names.

## Dirección visual aprobada

P01 — Panel operativo compacto (opción A), aprobado el 2026-12-13. Mantener una interfaz compacta, con identidad genérica y estructura consistente entre roles.

### Contrato visual aprobado

- Modo inicial: sistema (claro u oscuro automáticamente); mantener selección manual de sistema, claro y oscuro.
- Escritorio: menú lateral plegable para aprovechar el espacio de trabajo.
- Móvil: barra inferior fija para el comercial con Turnos, Agenda, Pendientes e Informes. Aplicar siempre los permisos y capacidades efectivos; no ampliar accesos.
- Ficha de atención: página dedicada, no modal; mostrar desde el principio todos los campos autorizados, sin exigir datos personales para finalizar una atención ordinaria.
- Finalizar: una sola acción, siempre fácilmente accesible durante el desplazamiento, sin quedar tapada ni interferir con el teclado virtual.
- Transferencias: disponibles desde la atención activa en la cola y desde su ficha, con la misma lógica, elegibilidad y protección de borradores existentes.
- Densidad: compacta sin sacrificar legibilidad, foco ni tamaño de los controles táctiles.
- Refresco: objetivo de 15–20 segundos para la información operativa, sin recargar la página completa ni perder datos introducidos; conservar las protecciones frente a cambios concurrentes, desconexión y formularios sucios.
- Iconografía: sencilla, local y acompañada de texto en las acciones principales; sin dependencias externas innecesarias.

P02 — Verde genérico predeterminado; conservar las seis paletas existentes. Esta dirección prevalece sobre cualquier detalle contradictorio de los bocetos de referencia. Los diseños detallados aún requieren aprobación del propietario; no se autoriza implementación con este documento.

Los objetivos son reducir desplazamientos, localizar rápidamente la atención activa, minimizar acciones repetitivas y presentar claramente el estado operativo.

### Elementos que desaparecen

- Turno rápido como flujo independiente.
- Creación detallada como segundo flujo.
- Botones individuales por categoría.
- Finalización directa alternativa.
- «Finalizar con datos».
- «Operativa diaria».
- «Operativa de tienda».
- Cabeceras repetidas sin información adicional.
- Selección de una única tienda comercial después del acceso.
- Acciones de exportación ambiguas respecto al listado visible.

### Elementos que adquieren protagonismo

- Atención activa.
- Llamar siguiente.
- Crear turno.
- Atender sin turno.
- Categoría.
- Tiempo de espera.
- Agenda.
- Pendientes.
- Informes.
- Estado de conexión y sincronización cuando requiera atención.

El descriptor funcional será **Gestión de turnos**, localizado y separado del nombre configurable de la aplicación.

### B01 delivery scope

The owner authorized B01 in the SOL assignment referencing the detailed ASTRA
plan and `BLOCK_B_VISUAL_PROPOSAL_READY_FOR_OWNER`. The shared navigation links
to existing views. Pure commercial accounts with one effective store land on
its queue, and mixed accounts use existing store and administration destinations.
Agenda and Pending follow-ups are shown according to the current field policy.
Queue, service form, agenda and reports retain their existing layouts and actions
until their respective assignments. Track B01 review and integration in #7.

## Sistema visual

| Elemento | Especificación |
|---|---|
| Tipografía | Familia local del sistema existente |
| Texto ordinario | 16 px |
| Texto secundario | 14 px |
| Metadatos | 13 px mínimo objetivo |
| Título móvil | 22–24 px |
| Título escritorio | 26–28 px |
| Título de sección | 17–18 px |
| Número de turno destacado | 32–40 px |
| Interlineado | 1,4–1,5 |
| Espaciado | 4, 8, 12, 16, 24 y 32 px |
| Márgenes móviles | 12–16 px |
| Márgenes escritorio | 20–24 px |
| Radio de componentes | 8–12 px |
| Altura táctil objetivo | 44–48 px |
| Navegación lateral | 208–224 px, plegable |

Mantener preferentemente medidas relativas para texto y dimensiones sensibles al zoom.

### Paletas actuales

| Paleta | Acento claro | Acento oscuro |
|---|---|---|
| Verde | `#14583E` | `#A7E0B7` |
| Azul | `#174B85` | `#A7D0FF` |
| Naranja | `#873D10` | `#FFBA84` |
| Violeta | `#61408C` | `#DFC4FF` |
| Turquesa | `#12605E` | `#94E4DB` |
| Grafito | `#424C59` | `#D5DCE7` |

Mantener los modos sistema, claro y oscuro.

El propietario aprobó el verde genérico como paleta predeterminada (P02) el 2026-12-13. Mantener las seis paletas, las preferencias existentes y los modos sistema, claro y oscuro; el modo inicial es sistema.

### Jerarquía de botones

| Nivel | Aplicación |
|---|---|
| Primario | Llamar siguiente, continuar atención o finalizar |
| Secundario | Crear turno, atender sin turno, transferir |
| Terciario | Filtros, navegación contextual, acciones auxiliares |
| Destructivo | Cancelación, retirada de acceso y acciones irreversibles |
| Inhabilitado | Operación temporalmente imposible, con causa comprensible |

## Refinamiento demostración 2 — 2026-12-16

Dirección solicitada: simplificar la gestión interna de tiendas y usuarios y recuperar espacio útil en móvil. Las siguientes son propuestas de interacción para validar incrementalmente; prevalecen los permisos y contratos aprobados. Se ha inspeccionado el código de las pantallas administrativas; las vistas internas no incluidas en el recorrido visual necesitan reproducción propia antes de atribuirles un defecto.

### Separar operación, ámbito y administración

| Rol | Navegación propuesta |
|---|---|
| Comercial | Turnos · Agenda · Pendientes · Informes (sin selector redundante de su única tienda). |
| Administrador de tienda | Turnos · Agenda · Informes · Equipo. Gestión de tienda solo si hay operaciones autorizadas; selector contextual únicamente cuando exista elección real. |
| Coordinador | Tiendas/resumen de ámbito · Turnos · Informes; agenda solo si existe permiso efectivo. No funciones de gestión de cuentas implícitas. |
| Superadministrador | Organizaciones · Usuarios · Configuración, con detalle contextual. Entradas globales solo cuando el ámbito ya esté autorizado; si no existe un listado global autorizado, mantener el acceso desde organización/tienda hasta su diseño y aprobación. |

El selector de organización/tienda no es un cambio de rol ni concede acceso. Las cuentas mixtas conservan acceso explícito a cada destino autorizado; mostrar modo y ámbito efectivos, no inferir uno por el menú. El menú personal queda para tema, idioma, dispositivos, contraseña y cerrar sesión; no duplicar Equipo/Gestión cuando ya están visibles, pero mantener una salida administrativa para el modo mixto comercial. No eliminar enlaces contextuales necesarios para regresar al ámbito anterior.

### Organización, tiendas y usuarios (C07.1/C07.2)

- Entrada de organización: listado y acción clara de añadir; detalle de organización con tiendas primero, búsqueda/filtro cuando la lista lo justifique y acción Añadir tienda separada del listado. Mantener zona horaria y validación actuales.
- Tienda: nombre, ámbito y acciones operativas/administrativas claramente diferenciadas; Equipo/Usuarios, roles y permisos en el contexto de la tienda. No confundir retirar una asignación con desactivar una cuenta; usar términos explícitos y conservar historial y auditoría.
- Usuarios: listado autorizado con búsqueda por nombre/usuario y filtros de rol, tienda y estado solo sobre datos ya accesibles. Mostrar asignación/estado cuando esté disponible sin inventar estados persistentes ni añadir consultas no autorizadas. Acción Añadir/invitar visible; detalles y acciones de cuenta desde un único punto contextual. Los flujos de invitación, alta directa, revocación y reasignación existentes siguen separados cuando su significado difiere. C07.2 resuelve el ciclo de vida pendiente con aprobación específica.
- Configuración: agrupar las opciones existentes por **Operativa** (categorías/campos y capacidades si están habilitadas), **Apariencia**, **Seguridad** (MFA y sesiones), **Privacidad** (retención y exportaciones). Evitar una fila de muchos botones en la lista de tiendas. No añadir pantallas o configuración persistente que no correspondan a una capacidad aprobada.
- Breadcrumbs sencillas y enlaces de retorno coherentes. Evitar menús anidados excesivos y páginas que repitan el mismo título. Confirmar con datos sintéticos, incluyendo 34 tiendas y cuentas con varios roles. Las propuestas W-12–W-14 siguientes son referencias históricas que se adaptan a esta organización más compacta; no se amplían derechos.

### Siguiente refinamiento administrativo — 2026-12-17

- C07.1 continúa con la ficha de organización y el equipo. Listar tiendas antes de los ajustes; mantener el alta y configuración como acciones claras. Entrada de gestión de usuarios por tienda autorizada, listado de comerciales primero, alta directa e invitación diferenciadas, botones y textos breves con espacio suficiente. Conservar instrucciones de seguridad esenciales, errores, foco y retornos. Un listado general de usuarios con tienda/rol/estado es una propuesta que exige alcance autorizado explícito, no una consecuencia del menú.
- Apariencia, identidad y valores predeterminados de organización compartidos por todas sus tiendas; conservar preferencias personales. Excepciones visuales por tienda únicamente en backlog.
- C07.3, propuesta separada: territorios configurables de cada organización, sin nombres predefinidos ni jerarquía múltiple inicial. Estudiar una asignación opcional por tienda, gestión y traslado auditados, coordinadores limitados a su ámbito autorizado. Las asignaciones actuales por tienda se conservan hasta aprobar el diseño de permisos y migración. No ampliar derechos en la UI. Usar datos ficticios y validaciones de ámbito en C11 cuando proceda.

### Refinamiento operativo

- U01: en móvil, reducir la altura combinada de navegación y acciones de atención; mantener Finalizar como acción primaria, traspaso secundario con selección y confirmación explícitas. Probar sin foco, al editar y con teclado, estados de error y reconexión. Preservar el formulario completo, los campos autorizados y el borrador en memoria; no trasladarlo a un modal ni introducir una segunda finalización.
- C04: flechas anterior/siguiente con nombre accesible, Hoy y selector de fecha compacto; calendario y resultados visibles antes. Filtros Todos/Hoy/Vencidos/Próximos/Sin programar con estado seleccionado. Mantener las rutas, políticas de búsqueda y privacidad.
- C03/C08: evitar paneles demasiado anchos, etiquetas repetidas y grupos de filtros innecesariamente altos; evaluar con datos poblados. No confundir una lista vacía con una avería ni introducir gráficos por decoración.
- C09/C10: título de marca con ancho flexible y salto natural de palabras; admitir varias líneas cuando el zoom o el nombre lo exijan, mantener logo proporcionado. Revisar la composición pública si falta contenido introductorio. Mantener identidad genérica y las seis paletas.
- C11: capturas focalizadas en los recorridos modificados, a 390 × 844 y 1440 × 900, con zoom y teclado cuando proceda. Validar geometría, visibilidad, foco y desbordamiento, no solo el tamaño de un icono. La aceptación física y accesibilidad manual son independientes.

## Navegación por rol

La tabla de navegación del refinamiento anterior sustituye la propuesta inicial de navegación administrativa. Se conserva el contrato de navegación del comercial.

La superadministración agrupará las siguientes secciones:

- Organizaciones y tiendas.
- Usuarios y permisos.
- Categorías y compañías.
- Capacidades.
- Apariencia.
- Privacidad.
- Seguridad y MFA.
- Sesiones.
- Idiomas.
- Sistema y Acerca de.

Las cuentas con varios roles conservarán un selector de ámbito cuando sea necesario. Cada modo operativo aplicará sus permisos específicos.

---

Los datos siguientes son ficticios.

## W-01. Comercial libre con cola vacía

Móvil 390 × 844.

```text
┌─────────────────────────────────────┐
│ Shift Manager                Ana ▾  │
│ Tienda Centro                       │
├─────────────────────────────────────┤
│ Turnos                              │
│                                     │
│ ● Disponible                        │
│                                     │
│ Categoría *                         │
│ [ Selecciona un motivo          ▾ ] │
│                                     │
│ [          Crear turno            ] │
│ [       Atender sin turno         ] │
│                                     │
├─────────────────────────────────────┤
│ En espera                       0   │
│                                     │
│ No hay clientes esperando.          │
│                                     │
├─────────────────────────────────────┤
│ Hoy                                 │
│ 8 atenciones        2 pendientes     │
│                                     │
├─────────────────────────────────────┤
│ Turnos  Agenda  Pendientes Informes │
└─────────────────────────────────────┘
```

La creación y atención inmediata comparten la selección de categoría. No aparece una acción FIFO utilizable cuando la cola está vacía.

## W-02. Comercial libre con clientes esperando

Móvil 390 × 844.

```text
┌─────────────────────────────────────┐
│ Shift Manager                Ana ▾  │
│ Tienda Centro                       │
├─────────────────────────────────────┤
│ Turnos                 ● Disponible │
│                                     │
│ [         Llamar siguiente        ] │
│                                     │
│ Categoría *                         │
│ [ Selecciona un motivo          ▾ ] │
│ [ Crear turno ] [Atender sin turno] │
│                                     │
├─────────────────────────────────────┤
│ En espera                       3   │
│                                     │
│ 042   Recogida              12 min  │
│       Cliente A           [Llamar]  │
│                                     │
│ 043   Consulta               8 min  │
│                          [Llamar]  │
│                                     │
│ 044   Información            3 min  │
│       Cliente B           [Llamar]  │
│                                     │
│ Ausentes (1)                     ›  │
├─────────────────────────────────────┤
│ Turnos  Agenda  Pendientes Informes │
└─────────────────────────────────────┘
```

El nombre solo aparece cuando existe y está autorizado. El estado de espera puede expresarse mediante la sección y una etiqueta accesible asociada a cada fila.

Llamar siguiente conserva el protagonismo visual.

## W-03. Comercial atendiendo

Móvil 390 × 844.

```text
┌─────────────────────────────────────┐
│ Shift Manager                Ana ▾  │
│ Tienda Centro                       │
├─────────────────────────────────────┤
│ Turnos                              │
│                                     │
│ Atención activa                     │
│                                     │
│  042       Recogida                 │
│            Atención  06:24          │
│                                     │
│ [       Continuar atención        ] │
│ [           Transferir            ] │
│                                     │
├─────────────────────────────────────┤
│ Nuevo turno en espera               │
│ [ Selecciona un motivo          ▾ ] │
│ [          Crear turno            ] │
│                                     │
├─────────────────────────────────────┤
│ En espera                       2   │
│ 043   Consulta               8 min  │
│ 044   Información            3 min  │
│                                     │
├─────────────────────────────────────┤
│ Turnos  Agenda  Pendientes Informes │
└─────────────────────────────────────┘
```

El comercial ocupado conserva la creación de turnos en espera.

La cola ofrece acceso a su ficha y transferencia. La finalización ordinaria se concentra en la ficha.

## W-04. Cola de escritorio

Escritorio 1440 × 900.

```text
┌─────────────────┬──────────────────────────────────────────────────────────┐
│ Shift Manager   │ Tienda Centro                              Ana ▾         │
│                 ├──────────────────────────────────────────────────────────┤
│ ● Turnos        │ Turnos                                     Disponible    │
│   Agenda        │                                                          │
│   Pendientes  2 │ [Llamar siguiente]                                       │
│   Informes      │                                                          │
│                 │ [Selecciona categoría ▾] [Crear turno] [Atender sin turno]│
│                 ├──────────────────────────────────────────────────────────┤
│                 │ En espera (3)                                            │
│                 │                                                          │
│                 │ Nº    Nombre       Categoría    Espera  Estado   Acción  │
│                 │ 042   Cliente A    Recogida     12 min  Espera   Llamar ⋮│
│                 │ 043   —            Consulta      8 min  Espera   Llamar ⋮│
│                 │ 044   Cliente B    Información   3 min  Espera   Llamar ⋮│
│                 │                                                          │
│                 │ Ausentes (1)                                      ›      │
│                 │                                                          │
│ Preferencias    │                                                          │
│ Acerca de       │                                                          │
└─────────────────┴──────────────────────────────────────────────────────────┘
```

En tablet, la tabla cambiará a filas compactas cuando el espacio disponible impida conservar columnas legibles.

## W-05. Ficha completa

Escritorio.

```text
┌──────────────────────────────────────────────────────────────────┐
│ ← Turnos       Atención 042                    Duración 06:24    │
├──────────────────────────────────────────────────────────────────┤
│                                                                  │
│ Motivo de atención *                                             │
│ [ Recogida                                                   ▾ ] │
│                                                                  │
│ Datos del cliente                                                │
│ Nombre                          Teléfono                         │
│ [                            ]  [                            ]   │
│                                                                  │
│ Tipo de documento               Documento                       │
│ [ DNI                      ▾ ]  [                            ]   │
│                                                                  │
│ Correo electrónico              Compañía actual                 │
│ [                            ]  [ Seleccionar              ▾ ]   │
│                                                                  │
│ Notas                                                            │
│ [                                                            ]   │
│ [                                                            ]   │
│                                                        0 / 500   │
│                                                                  │
│ □ Requiere seguimiento                                           │
│                                                                  │
├──────────────────────────────────────────────────────────────────┤
│ [Transferir]                                      [ Finalizar ]  │
└──────────────────────────────────────────────────────────────────┘
```

La compañía aparecerá cuando C02 se encuentre integrada y autorizada.

## W-06. Finalización sin datos personales

Móvil.

```text
┌─────────────────────────────────────┐
│ ← Turnos             Atención 042   │
│ Recogida                  06:24     │
├─────────────────────────────────────┤
│ Motivo de atención *                │
│ [ Recogida                      ▾ ] │
│                                     │
│ Datos del cliente                   │
│ Nombre                              │
│ [                                 ] │
│ Teléfono                            │
│ [                                 ] │
│ Documento                           │
│ [ DNI ▾ ] [                       ] │
│                                     │
│ Correo electrónico                  │
│ [                                 ] │
│                                     │
│ Notas                               │
│ [                                 ] │
│                             0/500   │
│ □ Requiere seguimiento              │
│                                     │
├─────────────────────────────────────┤
│ [Transferir]         [ Finalizar ]  │
└─────────────────────────────────────┘
```

La acción Finalizar permanecerá accesible mediante un área de acciones adaptada al viewport y al teclado virtual.

Con el motivo vigente y los campos opcionales vacíos, la finalización requiere una pulsación.

## W-07. Atención con seguimiento

```text
┌─────────────────────────────────────┐
│ ← Turnos             Atención 042   │
├─────────────────────────────────────┤
│ Motivo *                            │
│ [ Consulta                      ▾ ] │
│                                     │
│ Nombre recomendado                  │
│ [ Cliente A                       ] │
│                                     │
│ Teléfono o documento válido         │
│ [ Identificador sintético         ] │
│                                     │
│ ☑ Requiere seguimiento              │
│                                     │
│ Próxima acción *                    │
│ [ Consultar renovación de         ] │
│ [ terminal y confirmar opciones.  ] │
│                            54/500   │
│                                     │
│ ◉ Pendiente sin fecha               │
│ ○ Agendar                           │
│                                     │
├─────────────────────────────────────┤
│                       [Finalizar]   │
└─────────────────────────────────────┘
```

Seleccionar Agendar hará obligatorio el campo de fecha.

## W-08. Creación única categorizada

Una sola creación para todos los turnos en espera.

```text
┌─────────────────────────────────────┐
│ Crear turno                         │
│                                     │
│ Categoría *                         │
│ [ Selecciona un motivo          ▾ ] │
│                                     │
│   Consulta                          │
│   Recogida                          │
│   Información                       │
│   Incidencia                        │
│   Otros motivos configurados        │
│                                     │
│ Nombre opcional                     │
│ [                                 ] │
│                                     │
│ [          Crear turno            ] │
└─────────────────────────────────────┘
```

La primera entrega mostrará el selector y la acción de creación directamente en la cola.

El campo de nombre se añadirá al mismo componente cuando se encuentre aprobado C05. Su aparición podrá resolverse mediante ampliación progresiva.

La categoría vuelve a quedar sin seleccionar tras una creación confirmada para evitar reutilizaciones accidentales.

## W-09. Agenda semanal

```text
┌─────────────────────────────────────┐
│ Agenda                              │
│ [ Nombre, teléfono, documento, nota] │
│                                     │
│ ‹      7–13 diciembre          ›   │
│ L   M   X   J   V   S   D           │
│ 7   8   9  10  11  12  13           │
│                                     │
│ [Hoy] [Vencidos] [Próximos]         │
│                                     │
│ Hoy · 2 seguimientos                │
│                                     │
│ Cliente A                           │
│ Consultar renovación de terminal    │
│ [Reprogramar]           [Resolver]  │
│                                     │
│ Cliente B                           │
│ Confirmar disponibilidad            │
│ [Reprogramar]           [Resolver]  │
│                                     │
│ Sin fecha (4)                    ›  │
├─────────────────────────────────────┤
│ Turnos  Agenda  Pendientes Informes │
└─────────────────────────────────────┘
```

## W-10. Seguimientos pendientes

```text
┌─────────────────────────────────────┐
│ Pendientes                       7  │
│ [ Buscar por cliente o texto      ] │
│                                     │
│ [Todos] [Vencidos] [Sin fecha]      │
│                                     │
│ Vencidos                            │
│ Cliente A                  Hace 2 d │
│ Consultar opciones de iPhone        │
│ [Reprogramar]           [Resolver]  │
│                                     │
│ Hoy                                 │
│ Cliente B                           │
│ Revisar solicitud                   │
│ [Reprogramar]           [Resolver]  │
│                                     │
│ Sin fecha                           │
│ Seguimiento pendiente               │
│ [Agendar]               [Resolver]  │
├─────────────────────────────────────┤
│ Turnos  Agenda  Pendientes Informes │
└─────────────────────────────────────┘
```

Los filtros conservarán el contexto al abrir una ficha y regresar.

## W-11. Informes e historial personal

```text
┌─────────────────────────────────────┐
│ Informes                            │
│ [ Hoy ▾ ]              [ Exportar día ] │
│                                     │
│  12          2            10        │
│ Interv.   Transferidas   Cierres    │
│                                     │
│ [Resumen] [Historial] [Motivos]     │
│                                     │
│ [ Buscar en datos autorizados     ] │
│                                     │
│ 042   Recogida             09:16    │
│       Atención 8 min             ›  │
│                                     │
│ 041   Consulta             09:02    │
│       Transferida · 4 min        ›  │
│                                     │
│ 040   Información          08:54    │
│       Atención 3 min             ›  │
├─────────────────────────────────────┤
│ Turnos  Agenda  Pendientes Informes │
└─────────────────────────────────────┘
```

La exportación identificará el periodo y conjunto real de datos.

## W-12. Administración de tienda

```text
┌─────────────────────────────────────────────────────┐
│ Tienda Centro                        Administración │
├─────────────────────────────────────────────────────┤
│ Turnos   Equipo   Agenda   Informes   Gestión       │
│                                                     │
│ Equipo                              [Añadir comercial]│
│                                                     │
│ Comercial      Cuenta      Atención       Acciones  │
│ Comercial A    Activa      Disponible       ⋮       │
│ Comercial B    Activa      Atendiendo       ⋮       │
│ Comercial C    Invitada    Pendiente        ⋮       │
│                                                     │
│ Invitaciones pendientes                          ›  │
│ Asignaciones y cambios autorizados                 ›  │
└─────────────────────────────────────────────────────┘
```

## W-13. Coordinación multitienda

```text
┌─────────────────────────────────────────────────────┐
│ Coordinación                           12 tiendas   │
├─────────────────────────────────────────────────────┤
│ [Buscar tienda]             [Periodo ▾]             │
│                                                     │
│ Tienda       Espera   Activas   Cierres    Estado   │
│ Centro          3        2         18       Activa  │
│ Norte           1        1         12       Activa  │
│ Sur             0        0          8       Activa  │
│                                                     │
│ [Abrir tienda]                [Informes autorizados]│
└─────────────────────────────────────────────────────┘
```

## W-14. Superadministración

```text
┌────────────────────┬────────────────────────────────┐
│ Administración     │ Resumen                        │
│                    │                                │
│ Organizaciones     │ Organizaciones y tiendas       │
│ Usuarios y roles   │ Usuarios y autorizaciones      │
│ Categorías         │ Capacidades disponibles        │
│ Compañías          │                                │
│ Capacidades        │ Configuración                  │
│ Apariencia         │                                │
│ Privacidad         │ Seguridad y recuperación       │
│ Seguridad y MFA    │                                │
│ Sesiones           │ Versión instalada              │
│ Idiomas            │                                │
│ Acerca de          │                                │
└────────────────────┴────────────────────────────────┘
```

## W-15. Gestión de capacidades

```text
┌─────────────────────────────────────────────────────┐
│ Capacidades                                         │
│ Organización [Seleccionar                      ▾ ]  │
├─────────────────────────────────────────────────────┤
│ Capacidad          Estado              Revisión     │
│ Agenda             Activada                1        │
│ Correo SMTP        Sin configurar          1        │
│ Informes semanales Desactivada             1        │
│ Pantalla externa   Excluida                —        │
│                                                     │
│ Seguridad básica   Obligatoria                      │
│                                                     │
│ [Revisar cambios]                                   │
└─────────────────────────────────────────────────────┘
```

Las revisiones numéricas son ilustrativas. La implementación mostrará exclusivamente metadatos reales del paquete.

## W-16. Acerca de

```text
┌─────────────────────────────────────┐
│ Acerca de                           │
│                                     │
│ [Logo proporcionado]                │
│ Shift Manager                       │
│ Gestión de turnos                   │
│                                     │
│ Versión instalada                   │
│ [Versión real del paquete]          │
│ Canal [Canal verificado]            │
│ Revisión [SHA verificable]          │
│                                     │
│ by Roberto Ribes © 2026             │
│                                     │
│ Repositorio correspondiente      ›  │
│ Licencia del producto            ›  │
│ Avisos y licencias de terceros   ›  │
│ Fuentes correspondientes         ›  │
│ Capacidades instaladas           ›  │
└─────────────────────────────────────┘
```

El contenido se obtendrá de la versión realmente instalada.

La disponibilidad de fuentes correspondientes reflejará las obligaciones y evidencias verificadas del artefacto.

## Pulsaciones

| Acción | Objetivo |
|---|---:|
| Acceso comercial tras login con una tienda | 0 selecciones adicionales |
| Llamar siguiente y abrir ficha | 1 |
| Seleccionar manualmente un turno | 1 |
| Crear turno con categoría mediante selector cerrado | 3 interacciones habituales |
| Crear turno con categoría mediante selector ya abierto | 2 interacciones |
| Atención inmediata con categoría | 3 interacciones habituales |
| Continuar atención | 1 |
| Finalizar con motivo válido preseleccionado | 1 |
| Abrir Agenda | 1 |
| Abrir Pendientes | 1 |
| Abrir Informes | 1 |
| Abrir Historial | Máximo 2 |
| Recuperar ausente desde su fila | 1 |

La medición de creación categorizada contabiliza abrir selector, elegir categoría y confirmar.

La selección de categoría para crear un turno nuevo deberá ser independiente de llamar al siguiente cliente. El formulario de creación no debe bloquear FIFO o selección manual porque su categoría todavía esté vacía.

Esta separación de acciones constituye un criterio específico de A06 y B02.

## Matriz responsive

| Resolución | Objetivo |
|---|---|
| 320 × 568 | Reflow y anchura mínima |
| 360 × 800 | Regresión del smoke existente |
| 390 × 844 | Móvil prioritario |
| 768 × 1024 | Tablet y legibilidad de filas |
| 1024 × 768 | Transición entre distribuciones |
| 1440 × 900 | Escritorio prioritario |
| Zoom 200 % | Conservación de funcionalidad y legibilidad |
| Equivalente a 320 CSS px | Reflow y acceso a acciones |

### Primer viewport móvil

Con texto ordinario, en 390 × 844 y 360 × 800 deben resultar accesibles inicialmente:

- Acción principal disponible.
- Selector de categoría.
- Crear turno.
- Atender sin turno cuando corresponda.
- Continuar atención cuando exista una activa.
- Navegación principal.

El resto de la cola y las acciones secundarias podrán requerir desplazamiento.

## Accesibilidad

Revisar:

- Navegación completa mediante teclado.
- Orden de foco coherente.
- Foco visible.
- Etiquetas asociadas a los campos.
- Mensajes de error junto al campo y resumen cuando proceda.
- Contraste en todas las variantes relevantes.
- Información de estado independiente del color.
- Recuperación de foco después de refrescar.
- Compatibilidad con ampliación de texto.
- Controles táctiles con separación adecuada.
- Teclado virtual móvil.
- Lectura de números de turno.
- Nombres largos.
- Categorías extensas.
- Ausencia de desplazamiento horizontal accidental.

La comprobación geométrica es una evidencia de usabilidad. La conformidad de accesibilidad requerirá evaluar los criterios correspondientes de forma específica.

## Logos

Utilizar contenedores adaptables que preserven la relación de aspecto.

Comprobar:

- Logotipo horizontal.
- Logotipo vertical.
- Logotipo cuadrado.
- Transparencia.
- Fondo claro.
- Fondo oscuro.
- Iconos PWA.
- Espacio disponible al ampliar el texto.

La marca configurable deberá mantenerse separada de las etiquetas funcionales del producto.
