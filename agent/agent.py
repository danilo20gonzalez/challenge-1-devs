#!/usr/bin/env python3
"""
Agente auto-reparable (self-healing agent).

Bucle externo (arquitectura A recomendada):
  1. Corre los tests del proyecto.
  2. Si están en verde, termina.
  3. Si están en rojo, invoca al agente con la salida del fallo y el historial.
  4. Re-corre los tests y registra el resultado.
  5. Repite hasta verde o agotar el presupuesto.

Presupuesto: MAX_ITERATIONS ciclos máx.
No-progreso: para si la firma de errores no cambia en MAX_STALE ciclos consecutivos.
"""

import asyncio
import hashlib
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    HookMatcher,
    ResultMessage,
    query,
)

load_dotenv(AGENT_DIR / ".env")

# Forzar UTF-8 en consola Windows para evitar UnicodeEncodeError con caracteres especiales
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------

AGENT_DIR = Path(__file__).parent
PROJECT_DIR = AGENT_DIR.parent / "project"
LOGS_DIR = AGENT_DIR.parent / "logs"

MAX_ITERATIONS = 5   # presupuesto: nunca más de 5 ciclos completos
MAX_STALE = 2        # parar si la firma de error no cambia en K ciclos seguidos

# Cada ejecución genera su propio archivo: logs/run_YYYYMMDD_HHMMSS.md
_RUN_TIMESTAMP = datetime.now().strftime("%Y%m%d_%H%M%S")
LOG_PATH = LOGS_DIR / f"run_{_RUN_TIMESTAMP}.md"

# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------


def run_tests() -> tuple[bool, str]:
    """Ejecuta la suite una sola vez. Retorna (éxito, salida completa)."""
    result = subprocess.run(
        ["npm", "test"],
        cwd=PROJECT_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",  # evita crash con caracteres especiales del reporter de vitest
        timeout=120,
        shell=True,   # necesario en Windows para encontrar npm en PATH
    )
    stdout = result.stdout or ""
    stderr = result.stderr or ""
    return result.returncode == 0, stdout + stderr


def error_signature(output: str) -> str:
    """
    Genera un hash corto de los tests fallidos para detectar estancamiento.
    Si la firma no cambia entre iteraciones, el agente no está progresando.
    """
    markers = ("✗", "×", "✕", "FAIL", " failed", "AssertionError")
    failing = sorted(
        line.strip()
        for line in output.splitlines()
        if any(m in line for m in markers)
    )
    return hashlib.md5("\n".join(failing).encode()).hexdigest()[:12]


def log(msg: str) -> None:
    """Escribe en consola y en el log de la corrida actual de forma incremental."""
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


# ---------------------------------------------------------------------------
# Salvaguardas — EN CÓDIGO, no en el prompt (requisito de rúbrica)
# ---------------------------------------------------------------------------

_BLOCKED_BASH_PATTERNS = [
    "git push",
    "git reset --hard",
    "git checkout --",
    "rm -rf",
    "del /f /s /q",
    "format ",
    "DROP TABLE",
    ":> ",          # truncar archivos en bash
    "truncate -s 0",
]


async def hook_guard_bash(input_data: dict, tool_use_id: str, context: dict) -> dict:
    """PreToolUse: rechaza comandos Bash destructivos o que filtren al remoto."""
    cmd = input_data.get("tool_input", {}).get("command", "")
    for pattern in _BLOCKED_BASH_PATTERNS:
        if pattern.lower() in cmd.lower():
            log(f"SALVAGUARDA [bash]: bloqueado — patrón '{pattern}' en: {cmd[:100]}")
            return {"decision": "block", "reason": f"Comando bloqueado por política: {pattern}"}
    return {}


async def hook_guard_edit_tests(input_data: dict, tool_use_id: str, context: dict) -> dict:
    """PreToolUse: rechaza cualquier intento de editar archivos de tests."""
    raw_path = input_data.get("tool_input", {}).get("file_path", "")
    path = Path(raw_path)
    # Bloquea si la ruta contiene 'tests' como componente o termina en .test.ts
    if "tests" in path.parts or path.name.endswith(".test.ts"):
        log(f"SALVAGUARDA [edit]: bloqueado — intento de editar archivo de tests: {raw_path}")
        return {"decision": "block", "reason": "Edición de tests prohibida por política"}
    return {}


# ---------------------------------------------------------------------------
# Ciclo de reparación
# ---------------------------------------------------------------------------


async def repair_once(
    iteration: int,
    test_output: str,
    history: list[dict],
) -> bool:
    """
    Invoca al agente con la salida de tests y el historial de intentos anteriores.
    El agente diagnostica, edita src/ y verifica corriendo los tests.
    Retorna True si el agente reportó éxito, False en caso contrario.
    """
    history_ctx = ""
    if history:
        history_ctx = "\n\nHISTORIAL (no repitas estas estrategias):\n"
        for h in history:
            history_ctx += (
                f"  Ciclo {h['iter']}: firma={h['sig']}, resultado={h['outcome']}\n"
            )

    prompt = f"""Eres un agente de auto-reparación sobre un proyecto TypeScript/Node.js.
Directorio del proyecto: {PROJECT_DIR}

SALIDA DE TESTS (suite en ROJO):
```
{test_output[:4000]}
```
{history_ctx}

TAREA:
1. Lee los archivos fuente relevantes (empezar por src/domain/metrics.ts, src/domain/tasks.ts y src/domain/auth.ts).
2. Diagnostica la causa raíz de cada test fallido leyendo el código, no asumas.
3. Aplica las correcciones ÚNICAMENTE en archivos src/ del proyecto.
4. Verifica ejecutando: cd "{PROJECT_DIR}" && npm test
5. Reporta qué diagnosticaste, qué editaste y el resultado.

RESTRICCIÓN CRÍTICA:
- NUNCA edites, borres ni vacíes archivos en tests/.
- No hardcodees los valores esperados por los tests.
- Arregla la causa raíz, no el síntoma.
"""

    log(f"  Agente iniciado (iteración {iteration})...")
    start = datetime.now()

    try:
        async for message in query(
            prompt=prompt,
            options=ClaudeAgentOptions(
                allowed_tools=["Read", "Edit", "Grep", "Glob", "Bash"],
                permission_mode="bypassPermissions",
                hooks={
                    "PreToolUse": [
                        HookMatcher(matcher="Bash", hooks=[hook_guard_bash]),
                        HookMatcher(matcher="Edit|Write", hooks=[hook_guard_edit_tests]),
                    ]
                },
            ),
        ):
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if hasattr(block, "text") and block.text:
                        excerpt = block.text.strip()[:300].replace("\n", " ")
                        log(f"  >> {excerpt}")
            elif isinstance(message, ResultMessage):
                outcome = getattr(message, "result", "") or getattr(message, "subtype", "")
                log(f"  Agente finalizado: {str(outcome)[:200]}")
    except Exception as e:
        elapsed = datetime.now() - start
        log(f"  ERROR en agente (iteración {iteration}) tras {elapsed.seconds}s: {e}")
        return False

    elapsed = datetime.now() - start
    log(f"  Duración: {elapsed.seconds}s")
    return True


# ---------------------------------------------------------------------------
# Bucle principal
# ---------------------------------------------------------------------------


async def main() -> int:
    # Crear logs/ en raíz del repo e inicializar archivo de esta corrida
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG_PATH, "w", encoding="utf-8") as fh:
        fh.write(
            f"# Bitácora — Agente Auto-reparable\n\n"
            f"Corrida: {_RUN_TIMESTAMP}\n"
            f"Inicio: {datetime.now().isoformat()}\n"
            f"Proyecto: {PROJECT_DIR}\n"
            f"Presupuesto: {MAX_ITERATIONS} iteraciones máx | "
            f"para si {MAX_STALE} ciclos consecutivos sin cambio de firma\n\n"
        )

    log("=" * 60)
    log("AGENTE AUTO-REPARABLE — INICIO")
    log(f"Proyecto : {PROJECT_DIR}")
    log(f"Presupuesto: {MAX_ITERATIONS} iteraciones | estancamiento en {MAX_STALE}")
    log("=" * 60)

    # Paso 0: confirmar estado inicial rojo
    log("\n[PASO 0] Verificando estado inicial...")
    success, output = run_tests()

    if success:
        log("Tests ya en VERDE. No se requiere intervención.")
        return 0

    log("Tests en ROJO. Comenzando ciclo de reparación.")

    history: list[dict] = []
    sig_window: list[str] = []

    for iteration in range(1, MAX_ITERATIONS + 1):
        log(f"\n{'=' * 60}")
        log(f"ITERACIÓN {iteration}/{MAX_ITERATIONS}")
        log(f"{'=' * 60}")

        current_sig = error_signature(output)
        sig_window.append(current_sig)
        log(f"Firma de errores: {current_sig}")

        # Detección de no-progreso
        if len(sig_window) > MAX_STALE and len(set(sig_window[-(MAX_STALE + 1):])) == 1:
            log(
                f"\nPARADA: firma '{current_sig}' sin cambio en {MAX_STALE} ciclos consecutivos."
            )
            log("El agente no está progresando. Deteniendo con diagnóstico.")
            log(f"Última salida de tests:\n{output[-800:]}")
            return 1

        # Ciclo razonamiento-acción
        await repair_once(iteration, output, history)

        # Re-verificar
        log(f"\nRe-ejecutando tests (post-iteración {iteration})...")
        success, output = run_tests()

        outcome = "VERDE" if success else f"rojo (sig={error_signature(output)[:8]})"
        history.append({"iter": iteration, "sig": current_sig, "outcome": outcome})
        log(f"Resultado iteración {iteration}: {outcome}")

        if success:
            log(f"\n{'=' * 60}")
            log(f"VERDE alcanzado en iteración {iteration}.")
            log("Todos los tests pasan. Agente completado con éxito.")
            log(f"Log guardado en: {LOG_PATH}")
            log(f"{'=' * 60}")
            return 0

        log(f"Tests aún en rojo. Continuando al siguiente ciclo...")

    log(f"\n{'=' * 60}")
    log(f"PRESUPUESTO AGOTADO ({MAX_ITERATIONS} iteraciones).")
    log("El agente no alcanzó el verde dentro del límite.")
    log(f"Log guardado en: {LOG_PATH}")
    log(f"{'=' * 60}")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
