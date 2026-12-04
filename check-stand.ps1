$ErrorActionPreference = 'Stop'
$composeFile = Join-Path $PSScriptRoot 'compose.yaml'
$api = 'http://127.0.0.1:8000/api/tasks'

function Invoke-Compose {
    docker compose -f $composeFile @args | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed: $args" }
}

function New-Task($label, $priority, $deadline) {
    $body = @{
        operation = 'sha256'
        input_text = "scheduler-check: $label"
        priority = $priority
        deadline_at = $deadline.ToString('o')
    } | ConvertTo-Json
    (Invoke-RestMethod $api -Method Post -ContentType 'application/json' -Body $body).id
}

function Wait-Task($id, $status, $seconds = 45) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        $task = Invoke-RestMethod "$api/$id"
        if ($task.status -eq $status) { return $task }
        if ($task.status -in 'expired', 'failed', 'succeeded') { break }
        Start-Sleep -Milliseconds 200
    } while ($timer.Elapsed.TotalSeconds -lt $seconds)
    throw "Task ${id}: expected $status, got $($task.status)"
}

$previousDelay = $env:SCHEDULER_DEMO_DELAY
$env:SCHEDULER_DEMO_DELAY = '8'
try {
    Invoke-Compose up --build -d worker worker2
    Invoke-Compose stop worker worker2

    $deadline = [DateTimeOffset]::UtcNow.AddMinutes(4)
    $low = New-Task 'priority low' 'low' $deadline.AddMinutes(-1)
    $late = New-Task 'priority high late' 'high' $deadline
    $early = New-Task 'priority high early A' 'high' $deadline.AddSeconds(-30)
    $same = New-Task 'priority high early B' 'high' $deadline.AddSeconds(-30)
    $queuedExpiry = New-Task 'queued expiry' 'high' ([DateTimeOffset]::UtcNow.AddSeconds(2))
    Start-Sleep -Seconds 3
    Invoke-Compose start worker

    $expired = Wait-Task $queuedExpiry 'expired'
    if ($expired.attempt_count -ne 0 -or $null -ne $expired.result) {
        throw "Task ${queuedExpiry}: expired work was assigned or produced a result"
    }
    Write-Host "Queued deadline: #$queuedExpiry expired without an attempt"

    $expected = @($early, $same, $late, $low)
    $completed = foreach ($id in $expected) { Wait-Task $id 'succeeded' }
    $actual = @($completed | Sort-Object { [DateTimeOffset]$_.attempts[0].started_at } | ForEach-Object id)
    if (($actual -join ',') -ne ($expected -join ',')) {
        throw "Wrong claim order: $actual (expected $expected)"
    }
    Write-Host "Claim order: $actual (priority, deadline, FIFO)"

    Invoke-Compose start worker2
    $parallelA = New-Task 'parallel A' 'normal' ([DateTimeOffset]::UtcNow.AddMinutes(1))
    $parallelB = New-Task 'parallel B' 'normal' ([DateTimeOffset]::UtcNow.AddMinutes(1))
    $runningA = Wait-Task $parallelA 'running'
    $runningB = Wait-Task $parallelB 'running'
    if ($runningA.attempts[0].worker_id -eq $runningB.attempts[0].worker_id) {
        throw 'Parallel tasks were not assigned to different workers'
    }
    Wait-Task $parallelA 'succeeded' | Out-Null
    Wait-Task $parallelB 'succeeded' | Out-Null
    Write-Host "Parallel execution: #$parallelA and #$parallelB ran on different workers"

    $runningExpiry = New-Task 'running expiry' 'normal' ([DateTimeOffset]::UtcNow.AddSeconds(4))
    Wait-Task $runningExpiry 'running' | Out-Null
    $expired = Wait-Task $runningExpiry 'expired'
    if ($expired.attempt_count -ne 1 -or $expired.attempts[0].outcome -ne 'deadline' -or $null -ne $expired.result) {
        throw "Task ${runningExpiry}: wrong deadline outcome"
    }
    Write-Host "Running deadline: #$runningExpiry expired during attempt 1, no result"

    Invoke-Compose stop worker2
    $recovery = New-Task 'worker recovery' 'high' ([DateTimeOffset]::UtcNow.AddMinutes(2))
    $inFlight = Wait-Task $recovery 'running'
    $firstWorker = $inFlight.attempts[0].worker_id
    Invoke-Compose start worker2
    Invoke-Compose kill worker
    $recovered = Wait-Task $recovery 'succeeded'
    $attempts = $recovered.attempts
    if ($attempts.Count -ne 2 -or $attempts[0].outcome -ne 'lease_expired' -or
        $attempts[1].outcome -ne 'succeeded' -or $attempts[1].worker_id -eq $firstWorker -or
        $recovered.result.sha256 -ne 'bfccb831dabf88fa7e4389c70d5ebf2886ad04a705c4faf5dcb27c5bf5c55688') {
        throw "Task ${recovery}: recovery did not produce the expected result on another worker"
    }
    Write-Host "Recovery: #$recovery $firstWorker (lease_expired) -> $($attempts[1].worker_id) (succeeded)"
} finally {
    $env:SCHEDULER_DEMO_DELAY = $previousDelay
    Invoke-Compose up -d worker worker2
}
