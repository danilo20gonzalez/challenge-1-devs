# Agente Auto-reparable

Agente autónomo que detecta tests en rojo, diagnostica la causa raíz, aplica correcciones al código fuente y verifica el resultado — sin intervención humana.

## Qué hace

1. Corre `npm test` en `../project/` y confirma el estado rojo inicial.
2. Invoca al agente con la salida de tests y el historial de intentos previos.
3. El agente lee el código fuente, diagnostica y edita solo archivos `src/`.
4. Re-corre los tests y registra el resultado en `bitacora.md`.
5. Repite hasta verde o hasta agotar el presupuesto.

**Presupuesto:** 5 iteraciones máx. Para antes si la firma de errores no cambia en 2 ciclos seguidos (estancamiento detectado).

## Configuración

```bash
# 1. Crear entorno virtual
py -m venv .venv
.venv\Scripts\Activate.ps1   # Windows
# source .venv/bin/activate  # macOS/Linux

# 2. Instalar dependencias
pip install -r requirements.txt

# 3. Configurar token (nunca en el repo)
cp .env.example .env
# Elegir una opción en .env (ver abajo)
```

### Autenticación

| Opción | Variables | Cuándo usarla |
|--------|-----------|---------------|
| OAuth (recomendado) | `CLAUDE_CODE_OAUTH_TOKEN` | Token generado con `claude setup-token` |
| API key Anthropic | `ANTHROPIC_API_KEY` | Cuenta directa de Anthropic |
| Gateway FIT | `ANTHROPIC_API_KEY` + `ANTHROPIC_BASE_URL` + `ANTHROPIC_MODEL` | Gateway interno de FIT (sin límite de sesión) |

Con el gateway FIT se probó exitosamente con `fit-monster-qwen-coder` (Qwen 3 Coder 30B).

## Ejecución headless

```bash
python agent.py
```

La bitácora incremental de cada corrida se escribe en `logs/run_YYYYMMDD_HHMMSS.md` mientras el agente trabaja.

## Salvaguardas (en código)

- `allowed_tools`: el agente solo puede usar `Read`, `Edit`, `Grep`, `Glob`, `Bash`.
- `PreToolUse / hook_guard_bash`: bloquea `git push`, `rm -rf`, `git reset --hard` y otros comandos destructivos.
- `PreToolUse / hook_guard_edit_tests`: bloquea cualquier edición de archivos en `tests/`.
- `permission_mode="bypassPermissions"`: el agente corre headless; las salvaguardas están en los hooks, no en prompts.

## Criterio de parada

| Condición | Acción |
|---|---|
| Todos los tests pasan | Retorna 0 (éxito) |
| 5 iteraciones sin verde | Retorna 1 (presupuesto agotado) |
| Misma firma de error 2 ciclos seguidos | Retorna 1 (estancamiento) |

## Artefactos generados

Cada ejecución crea su propio archivo en `../logs/`:

```
logs/
├── run_20260715_163000.md   ← corrida 1
├── run_20260715_170500.md   ← corrida 2
└── ...
```

Cada archivo contiene el registro completo: firma de errores, razonamiento del agente y resultado por iteración.
