param([ValidateSet('ocr', 'speak', 'test', 'voices')][string]$Mode = 'ocr')
# ASCII source for Windows PowerShell 5.1. Only the payload travels on stdin.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
    $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
}
function Wait-Result($operation, [Type]$type) {
    $asTask.MakeGenericMethod($type).Invoke($null, @($operation)).GetAwaiter().GetResult()
}

if ($Mode -ne 'ocr') {
    $voice = [Windows.Media.SpeechSynthesis.SpeechSynthesizer,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime]::new()
    $voices = @([Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices | Where-Object Language -like 'hu-*')
    if ($Mode -eq 'voices') {
        [Console]::WriteLine((ConvertTo-Json -InputObject @($voices | ForEach-Object DisplayName) -Compress))
        $voice.Dispose()
        exit
    }
    $options = [Console]::ReadLine() | ConvertFrom-Json
    function Start-Part($part) {
        $hu = $voices | Where-Object { !$part.voice -or $_.DisplayName -eq $part.voice } | Select-Object -First 1
        if (!$hu) { throw 'Missing Windows Hungarian speech voice' }
        $voice.Voice = $hu
        $voice.Options.SpeakingRate = [double]$options.speed
        return $voice.SynthesizeTextToStreamAsync($part.message)
    }
    $parts = @($options.parts)
    if ($parts.Count) { $pending = Start-Part $parts[0] }
    for ($i = 0; $i -lt $parts.Count; $i++) {
        $audio = Wait-Result $pending ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime])
        # Prepare the next phrase while this one plays.
        if ($i + 1 -lt $parts.Count) { $pending = Start-Part $parts[$i + 1] }
        $stream = [IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($audio)
        $player = [Media.SoundPlayer]::new($stream)
        $player.Load()
        if ($Mode -eq 'speak') { $player.PlaySync() }
        $player.Dispose()
        $stream.Dispose()
    }
    $voice.Dispose()
    exit
}

$lang = [Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]::new('hu')
$engine = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]::TryCreateFromLanguage($lang)
if (!$engine) { throw 'Missing Windows Hungarian OCR' }
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime] | Out-Null
while ($null -ne ($line = [Console]::ReadLine())) {
    $data = [IO.MemoryStream]::new([Convert]::FromBase64String($line))
    $inputStream = [IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($data)
    $decoder = Wait-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($inputStream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Wait-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime])
    $result = Wait-Result ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime])
    $rows = @($result.Lines | ForEach-Object {
        $word = $_.Words | Select-Object -First 1
        $box = $word.BoundingRect
        [pscustomobject]@{x=[int]($box.X); y=[int]($box.Y); h=[int]($box.Height); t=$_.Text}
    })
    [Console]::WriteLine((ConvertTo-Json -InputObject $rows -Compress))
    $bitmap.Dispose()
    $inputStream.Dispose()
    $data.Dispose()
}
