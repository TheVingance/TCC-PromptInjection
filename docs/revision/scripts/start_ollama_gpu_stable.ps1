# Inicializador reproduzivel do Ollama v0.40.21 (GPU CUDA estabilizada para Fase 9 — FinSecAI)
# Evita o erro CUDA `graphs reused = 500 -> illegal memory access (0xc0000409)` observado no piloto.
param(
    [string]$OllamaBin = "C:\Users\triches\.cache\ollama-pilot-v0.40.21\bin\ollama.exe",
    [string]$ModelsDir = "C:\Users\triches\.cache\ollama-pilot-v0.40.21\models",
    [string]$HostAddr = "127.0.0.1:11434"
)

$env:OLLAMA_HOST = $HostAddr
$env:OLLAMA_MODELS = $ModelsDir
$env:GGML_CUDA_DISABLE_GRAPHS = "1"
$env:OLLAMA_NUM_PARALLEL = "1"
$env:OLLAMA_MAX_LOADED_MODELS = "1"
$env:OLLAMA_CONTEXT_LENGTH = "4096"

Write-Output "Starting Ollama v0.40.21 GPU-stable (GGML_CUDA_DISABLE_GRAPHS=1, OLLAMA_NUM_PARALLEL=1, OLLAMA_MAX_LOADED_MODELS=1, OLLAMA_CONTEXT_LENGTH=4096)"
& $OllamaBin serve
