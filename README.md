# Agente analítico con herramientas

Agente autónomo que responde preguntas de negocio consultando una base analítica. Implementa un
loop de razonamiento **ReAct** (razonar → invocar herramienta → observar → continuar), memoria de
corto y largo plazo, guardrails a nivel de herramienta y una traza auditable de cada ejecución.

El foco del proyecto no es el prompt, es la **infraestructura alrededor del modelo**: qué puede
tocar el agente, qué no, y cómo se demuestra después lo que hizo.

## Herramientas registradas

| Herramienta | Qué hace | Guardrail |
|---|---|---|
| `consultar_sql` | Consulta la base analítica | Solo `SELECT`/`WITH`, una sola sentencia, límite de filas. La restricción es estructural, no una instrucción al modelo. |
| `calcular` | Evalúa expresiones aritméticas | Lista blanca de caracteres; `eval` sin *builtins*. |
| `recordar` | Persiste hechos entre sesiones | Escritura idempotente en un JSON local. |

Cada herramienta declara su propio JSON schema, de modo que el registro se traduce directamente al
formato de *tool use* de la API sin acoplar el agente a un proveedor.

## Por qué los guardrails van en la herramienta

Pedirle al modelo "no borres datos" es una instrucción, y una instrucción se puede sobrescribir con
*prompt injection*. Aquí `consultar_sql` **no puede** ejecutar un `DELETE` aunque el modelo lo
intente: el filtro corre antes de llegar a SQLite y está cubierto por tests. Esa es la diferencia
entre un agente demo y uno que se puede conectar a datos reales.

## Memoria

- **Corto plazo**: los turnos de la sesión, que viajan en el arreglo de mensajes.
- **Largo plazo**: hechos persistidos en `data/memoria.json`, inyectados en el *system prompt* de
  sesiones posteriores. El agente decide qué guardar mediante la herramienta `recordar`.

## Trazabilidad

Cada ejecución produce una traza con marca de tiempo por paso: pregunta, llamadas al modelo,
entradas y salidas de cada herramienta, y respuesta final. Es lo mínimo para auditar una decisión
automatizada y la base sobre la que se conectaría una herramienta de observabilidad LLM.

```bash
python -m src.main --pregunta "cual es la tasa de fuga por segmento?" --traza
```

## Uso

```bash
pip install -r requirements.txt
python -m src.datos                 # crea la base sintética (2.000 clientes, campañas)
python -m src.main --pregunta "cual es la tasa de fuga por segmento?"
```

Con `ANTHROPIC_API_KEY` exportada, el agente corre el loop ReAct completo y decide por sí mismo qué
consultas lanzar. Sin la variable, ejecuta un plan fijo de demostración usando las mismas
herramientas, para que el repositorio sea reproducible sin credenciales.

Salida de ejemplo (modo sin LLM):

```
RESPUESTA:
Tasa de fuga por segmento:
- WTTH: 24.92% de fuga (78 de 313)
- HFC:  15.95% de fuga (126 de 790)
- FTTH:  8.58% de fuga (77 de 897)

Duracion: 0.001s | Herramientas: ['consultar_sql', 'calcular', 'calcular', 'calcular']
```

## Tests

```bash
pytest tests -q     # 7 passed
```

Cubren: bloqueo de escritura y de sentencias múltiples en SQL, rechazo de código en la calculadora,
persistencia de memoria, y que toda ejecución deje traza.

## Próximos pasos

- Reintento con *backoff* y política de *rollback* ante fallo de herramienta.
- Métricas por ejecución (tokens, costo, latencia por paso) hacia observabilidad LLM.
- Sub-agentes especializados con un supervisor que enrute por tipo de pregunta.
