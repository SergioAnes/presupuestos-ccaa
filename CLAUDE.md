# CLAUDE.md

Proyecto: web estática (Next.js + TypeScript) que compara el gasto liquidado de las comunidades autónomas.
Primera versión: Madrid y Cataluña, 2022, 2023 y 2024. Proyecto hermano de `sanidad-ccaa` (mismo estilo y mismas reglas).

## Estructura

- Cuatro pestañas por `#hash` (`#resumen`, `#gasto`, `#ingresos` (Ingresos y financiación), `#metodo`, con `?anio=…&u=…&ficha=…`), cada una con «Siguiente».
  Resumen: tarjetas, «De cada 100 €» (redondeo normal, puede no sumar 100), titulares y diferencias que destacan. En qué gastan:
  barras, puente y tabla. Ingresos y deuda. Cómo leer los datos + «Lo que no se compara». Contenido (`src/components/App.tsx`, React): tarjetas, «De cada 100 € que gastan» (barras al 100 % por área),
  titulares automáticos (solo cifras, sin valorar), «En qué gasta cada una» (barras por área, desplegables por política),
  «Dónde está la diferencia» (puente de Madrid a Cataluña), tabla ordenable con descarga CSV, «Lo que no se compara» y
  «Cómo leer los datos» (`#metodo`). Al pulsar un área o política se abre su ficha (`<dialog>`) con el desglose por
  capítulos («En qué se va el dinero»; los capítulos no están depurados de IFL y PAC: se avisa).
  Ficha: «?» junto a cada capítulo (texto en `CAPITULOS` de `datos.ts`) y fila gris con el dinero que solo se reparte (IFL y PAC).
- Después del puente: «¿De dónde sale el dinero?» (ingresos por capítulos, sin préstamos; gasto sin depurar porque IFL y PAC
  también son ingreso), «Deuda» (Banco de España + capítulos 9 y 3) y «Evolución desde 2002» (`src/components/Dinero.tsx`).
  La evolución solo usa medidas que no incluyen IFL ni PAC (deuda, intereses, personal, compras, inversiones, impuestos):
  la serie de Hacienda va por capítulos y sin depurar. Empieza en 2002 (traspasos del INSALUD). Euros corrientes.
- «Cómo ha cambiado» (`src/components/Cambios.tsx`, pestaña «En qué gastan»): variación del gasto por habitante de cada
  política entre dos años, «sin inflación» (euros del último año) o euros de cada año; la ficha lleva un minigráfico
  2022-2024. IPC general nacional, media anual (`python scripts/extraer_ipc.py`, igual que sanidad-ccaa); la evolución
  desde 2002 también tiene el interruptor. Saltos grandes: sin explicarlos (la fuente no lo hace).
  Serie IPC290751 (tabla 24077, enlazada, base 2025); la de base 2021 (IPC251852) se congeló en dic. 2025. Mismas
  subidas de precios (≤ 0,002 %): al cambiar, 38 de 1.550 cifras variaron en la última cifra.
- Pareja comparada genérica: en `App.tsx`, `const [A, B] = CCAA` (A base: «B menos A»); colores por posición
  (`COLOR_CCAA`); competencias singulares y sus textos en `COMPETENCIAS_SINGULARES` y `COMPETENCIA_NOTA` (`datos.ts`).
  No escribir nombres de comunidades a mano en los componentes (salvo notas que son de una comunidad, como los Mossos).
- Variaciones inusuales (`INUSUALES` en `datos.ts`): cambio de una política respecto al año anterior, sin inflación,
  ≥ 30 % y ≥ 10 € por habitante. Se marcan con «!» en «Cómo ha cambiado», en la ficha y en su minigráfico; sin explicarlas.
  Con más comunidades, pasar al criterio de sanidad-ccaa (z robusta frente a las demás).
- Selector de unidad: € por habitante o millones (el «% de su gasto» lo cubre «De cada 100 €»). Botón «Compartir».
- Iconos propios en `src/components/Icono.tsx`. Colores de áreas `--a1…--a9` (validados para daltonismo en ese orden).
- `public/og.png`: vista previa al compartir (captura 1200×630 de la cabecera); regenerarla si cambia mucho el diseño.
- `src/lib/datos.ts`: cálculos y nombres cortos de las políticas. Colores: Madrid `--s1`, Cataluña `--s2` (validados para daltonismo).

## Reglas de datos

- Nunca inventar cifras ni opinar: solo hechos y explicaciones de la fuente. Tono neutral (la idea nació de un debate político).
- `src/data/gasto.json` se genera con `python scripts/extraer_liquidaciones.py` a partir de las descargas de Hacienda
  (liquidación de presupuestos de las CCAA, **datos consolidados**) en `datos-originales/`: «Clasificación Funcional»
  (trae la columna depurada de IFL y PAC), «Clasificación Funcional por capítulos» y «Organismos y Entidades incluidos
  consolidación». Los ficheros se identifican por su contenido (año y comunidad), no por el nombre. No editar a mano.
- `extraer_liquidaciones.py` también lee «Ingresos y Gastos por capítulos» y «Serie Consolidados» (comprueba que cuadran
  con la clasificación funcional capítulo a capítulo) y la deuda del Banco de España (`datos-originales/bde/be1309.csv`,
  cuadro 13.9, miles de euros, saldo de diciembre).
- «Ingresos y Gastos por capítulos depurados IFL y PAC» (`economica_dep`): «¿De dónde sale el dinero?» y las transferencias de
  «¿Por qué…?» usan esta versión. El script comprueba que, sin capítulos 8 y 9, su gasto es el gasto comparado. Da el reparto
  por capítulos de lo que solo se reparte en todo el presupuesto (casi todo capítulo 4), no por política: la ficha lo dice.
  «Clasificación Funcional por capítulos depurados» sigue dando error en la web de Hacienda.
- Población: INE, Estadística Continua de Población, 1 de julio (series ECP115490 y ECP115494 en `datos-originales/ine/`,
  comprobadas con la tabla 56940).
- Gasto comparado = obligaciones depuradas de IFL y PAC − capítulo 8 − capítulo 9 (la deuda queda en intereses).
  Gasto comparado + cap. 9 + cap. 8 + IFL/PAC = total de Hacienda (lo comprueban los tests).
- Política 13 (seguridad y prisiones): competencias distintas (Estatut arts. 164 y 168), se marca «≠ competencias».
  En Madrid las paga el Estado; no imputar estimaciones del gasto estatal (cuentas territorializadas: supuestos de reparto).
- Sistema de financiación: `extraer_liquidaciones.py` lee los cuadros de la liquidación (`datos-originales/liquidacion-sfa/
  cuadros-liquidacion-AAAA.xlsx`) de las 15 comunidades de régimen común (País Vasco y Navarra no están: concierto y
  convenio). Comprueba capacidad + Fondo de Garantía + Suficiencia = recursos y la coherencia entre cuadros. La población
  ajustada se toma del cuadro 1.9.1, columna «Unidades de necesidad · Población Ajustada».
  «¿Por qué A gasta más que B?» (`src/components/PorQue.tsx`) es genérico para cualquier pareja: textos calculados, sin
  causas. Financiación homogénea por habitante ajustado + fondos de Competitividad y Cooperación = cálculo propio (decirlo).
  «Sin competencias singulares» usa `COMPETENCIAS_SINGULARES` de `datos.ts` (hoy CT: 13; al añadir PV y NC, su policía).
  La parte del gasto no cubierta por el sistema no se reparte entre causas (otros ingresos, déficit): decir que no se puede.
  Mossos: la liquidación de 2022 (cuadro 1.10.1.1) recoge su financiación dentro del Fondo de Suficiencia de Cataluña.
- Diputaciones: Madrid es uniprovincial; las cuatro catalanas no están en estas cifras. Se avisa en el método.
- La tabla del tuit que inspiró la web (28.142.468 / 47.156.287, 2022) no se reproduce con los datos publicados hoy.
- `datos-originales/` no se sube a git.

## Vigilante de fuentes

- `scripts/vigilar_fuentes.py` (lo ejecuta `.github/workflows/vigilante.yml` el día 2 de febrero, junio y octubre,
  7:17 UTC) compara lo que publica cada fuente con lo que tiene `src/data` y abre un issue (etiqueta `vigilante`) por
  novedad: qué ha salido, dónde, qué descargar, a qué carpeta y qué script ejecutar. No cambia datos ni depende de
  `datos-originales/`. Solo biblioteca estándar (lee los .xlsx de la IGAE con `zipfile`).
- Cómo detecta (por contenido, no por bytes): portada de las liquidaciones de Hacienda («Datos hasta AAAA» e
  «Información actualizada a…», frente a `FECHA_LIQUIDACIONES` del script: las descargas no traen la fecha; actualizarla
  al cargar datos), enlaces `cuadros-liquidacion-AAAA.xlsx` del sistema de financiación, fila «DIC AAAA» y cifras de los
  años de la web en `be1309.csv`, fecha de actualización y «(P)» de las hojas que usa `extraer_igae.py` (cada hoja de un
  libro de la IGAE puede tener otra fecha), población a 1 de julio de 2002 al último año de la web (revisiones) y último
  año completo del IPC (falla si la serie lleva más de 4 meses sin datos: posible serie congelada).
- La IGAE de un año sin liquidación de Hacienda no se avisa (no se puede usar).
- `www.hacienda.gob.es` (sistema de financiación) no responde desde GitHub (sanidad-ccaa, 12/2026): `solo_local=True`,
  recordatorio en octubre y comprobación en local con `--todas`. Si otra web falla siempre desde GitHub, marcarla igual.
- Pruebas: `--simular-desfase` (la web un periodo por detrás; en población finge una revisión del último año),
  `--hoy AAAA-MM-DD` (recordatorios). `--issues` con `--simular-desfase` solo contra un servidor local (`GITHUB_API_URL`).
- GitHub desactiva las tareas programadas de un repositorio público tras 60 días sin commits (avisa por correo a quien
  cambió el horario); se reactiva en Actions → «Vigilante de fuentes» → «Enable workflow». Con tres ejecuciones al año
  pasará a menudo: comprobarlo antes de febrero, junio y octubre.

## Comandos

- `npm run dev`, `npm test` (desde `C:\Proyectos\presupuestos-ccaa` con C mayúscula), `npm run build` (exporta a `out/`).
- En PowerShell, `npm.cmd` / `npx.cmd`.
