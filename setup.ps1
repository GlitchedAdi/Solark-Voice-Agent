# Installs Sol into .venv and downloads the speech models. Safe to run again.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-Location $PSScriptRoot
$py = '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
  py -3.11 -m venv .venv
  if ($LASTEXITCODE) { throw 'Python 3.11 is needed: winget install Python.Python.3.11' }
}
if (Get-Command uv -ErrorAction SilentlyContinue) { uv pip install --python $py -r requirements.txt }
else { & $py -m pip install -r requirements.txt }
if ($LASTEXITCODE) { throw 'Installing packages failed' }
if ((Get-Command nvidia-smi -ErrorAction SilentlyContinue) -and -not (Test-Path .venv\gpu\onnxruntime)) {
  # Lets the voice use the graphics card. 1.26 is the last version for CUDA 12, which speech recognition needs. It has a
  # folder of its own because it would overwrite the normal onnxruntime. Sol works without it, only slower.
  Write-Host 'Downloading the graphics card support for the voice (about 400 MB)'
  $gpu = 'onnxruntime-gpu==1.26.0', 'nvidia-cuda-runtime-cu12', 'nvidia-cufft-cu12==11.*'
  if (Get-Command uv -ErrorAction SilentlyContinue) { uv pip install --python $py --no-deps --target .venv\gpu @gpu }
  else { & $py -m pip install --no-deps --target .venv\gpu @gpu }
  if ($LASTEXITCODE) {
    Write-Host 'That did not work, so the voice will use the processor.'
    Remove-Item -Recurse -Force .venv\gpu -ErrorAction SilentlyContinue
  }
}
New-Item -ItemType Directory -Force models | Out-Null
$base = 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0'
foreach ($f in 'kokoro-v1.0.onnx', 'voices-v1.0.bin') {
  if (-not (Test-Path "models\$f")) {
    Write-Host "Downloading $f"
    Invoke-WebRequest "$base/$f" -OutFile "models\$f.part" -UseBasicParsing
    Move-Item "models\$f.part" "models\$f"
  }
}
$env:HF_HUB_DISABLE_XET = '1'  # its transfer method can stall
& $py -c "from faster_whisper import download_model; [download_model(n, output_dir='models/whisper-'+n) for n in ('large-v3-turbo','small')]"
if ($LASTEXITCODE) { throw 'Downloading the speech recognition models failed' }
Set-Content .venv\installed 'yes'  # start.bat runs this script again until it gets this far
Write-Host 'Done. Sol asks for a Gemini key the first time it starts.'
