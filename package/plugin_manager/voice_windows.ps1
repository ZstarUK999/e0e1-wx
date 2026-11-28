param([Parameter(Mandatory=$true)][string]$RequestPath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$voiceRequest = Get-Content -LiteralPath $RequestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$voiceSynth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    try {
        $voiceSynth.SelectVoice([string]$voiceRequest.voice)
    } catch {
        # Windows PowerShell's .NET Framework omits OneCore voices from its list.
        # Select the installed token directly, without modifying the registry.
        $voiceRegistry = 'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens'
        $voiceTokenKey = Get-ChildItem -LiteralPath $voiceRegistry | Where-Object {
            (Get-ItemProperty -LiteralPath ($_.PSPath + '\Attributes')).Name -eq [string]$voiceRequest.voice
        } | Select-Object -First 1
        if ($null -eq $voiceTokenKey) { throw 'Selected Windows voice is not installed.' }
        $sapiVoice = New-Object -ComObject SAPI.SpVoice
        $sapiToken = New-Object -ComObject SAPI.SpObjectToken
        $sapiToken.SetId('HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\' + $voiceTokenKey.PSChildName)
        $sapiVoice.Voice = $sapiToken
        $sapiVoice.Rate = [int]$voiceRequest.rate
        $sapiFile = New-Object -ComObject SAPI.SpFileStream
        try {
            $sapiFile.Open([string]$voiceRequest.output, 3)
            $sapiVoice.AudioOutputStream = $sapiFile
            $null = $sapiVoice.Speak([string]$voiceRequest.text)
        } finally {
            $sapiFile.Close()
            $null = [System.Runtime.InteropServices.Marshal]::ReleaseComObject($sapiFile)
            $null = [System.Runtime.InteropServices.Marshal]::ReleaseComObject($sapiToken)
            $null = [System.Runtime.InteropServices.Marshal]::ReleaseComObject($sapiVoice)
        }
        exit 0
    }
    $voiceSynth.Rate = [int]$voiceRequest.rate
    $voiceFormat = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(24000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
    $voiceSynth.SetOutputToWaveFile([string]$voiceRequest.output, $voiceFormat)
    $voiceSynth.Speak([string]$voiceRequest.text)
} finally {
    $voiceSynth.Dispose()
}
