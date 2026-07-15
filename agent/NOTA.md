# Nota corta — Agente Auto-reparable

## Alcance

Agente que corre la suite de tests de un proyecto TypeScript/Node.js, diagnostica fallas en la salida, edita archivos `src/` para corregir la causa raíz, verifica con la suite real y repite hasta el verde o agotar su presupuesto. Solo opera sobre archivos de producto (nunca tests/).

## Criterio de parada

Tres condiciones:

1. **Verde** — todos los tests pasan → retorna 0.
2. **Presupuesto agotado** — 5 iteraciones completadas sin verde → retorna 1.
3. **Estancamiento** — la firma de errores (hash de los tests fallidos) no cambia en 2 ciclos consecutivos → retorna 1 con diagnóstico.

## Cómo se evita el bucle infinito

El bucle externo en Python controla estrictamente las iteraciones (5 máx) y la detección de no-progreso. Si el agente repite la misma corrección sin cambiar la firma de error, se detiene automáticamente. Además, el historial de intentos se pasa en cada invocación para que el agente no repita estrategias fallidas.

## Qué hace cuando no puede arreglar algo

Si el agente falla por un error externo (límite de sesión, timeout, error del modelo), el try/except captura la excepción, registra el error y la iteración continúa sin morir el bucle. Si el presupuesto se agota o se detecta estancamiento, se detiene con la última salida de tests como diagnóstico.

## Qué faltó por tiempo / limitaciones

- El log de la corrida exitosa solo captura el primer fragmento del razonamiento del agente (primeros 300 caracteres). Idealmente mostraría más detalle.
- No se implementó retry automático ante rate-limit del modelo (solo captura la excepción y sigue).
- Las rutas absolutas en la bitácora dificultan leerla en otro equipo.
