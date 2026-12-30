[CmdletBinding()]
param(
    [string]$DumpPreview, [string]$SnapshotJson,
    [switch]$Compact, [switch]$Expanded, [switch]$Weekly, [switch]$FiveHour,
    [ValidateSet('dark','light')][string]$Theme,
    [ValidateSet('slate','sage','graphite','plum','triband')][string]$Palette,
    [switch]$CheckOnly
)

if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') {
    Write-Warning '当前语言模式受限，无法启动浮窗。Restricted language mode. Use triplus quota --summary or triplus dashboard.'
    exit 2
}

$ErrorActionPreference = 'Stop'
$offline = $CheckOnly -or [bool]$DumpPreview
$mutex = $null
$ownsMutex = $false
$notifyIcon = $null
$timer = $null
$jobHandle = $null
$worker = $null
$cancel = $null
$subscription = $null
$menu = $null
$icon = $null
$eventId = 'Triplus.HUD.UserPreferenceChanged'
$source = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'src'
$state = @{
    small = $false; week = $false; pinned = $true; minutes = 5; palette = 'slate'
    snapshot = $null; status = ''; next = [datetime]::MaxValue
}

# The same visual tree is measured in DIPs for both desktop and offline output.
$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Triplus" WindowStyle="None" AllowsTransparency="True"
        Background="Transparent" ResizeMode="NoResize" ShowInTaskbar="False"
        WindowStartupLocation="Manual" Width="332" Height="198">
  <Border x:Name="Surface" CornerRadius="17" BorderThickness="1" Padding="12"
          TextElement.FontFamily="Segoe UI, Microsoft YaHei UI" TextElement.FontSize="12"
          TextOptions.TextFormattingMode="Ideal" TextOptions.TextRenderingMode="Grayscale">
    <Border.Resources>
      <Style TargetType="Button">
        <Setter Property="Focusable" Value="False"/>
        <Setter Property="Cursor" Value="Hand"/>
        <Setter Property="Width" Value="22"/>
        <Setter Property="Height" Value="21"/>
        <Setter Property="Margin" Value="3,0,0,0"/>
        <Setter Property="FontFamily" Value="Segoe MDL2 Assets"/>
        <Setter Property="FontSize" Value="11"/>
        <Setter Property="Template">
          <Setter.Value>
            <ControlTemplate TargetType="Button">
              <Border x:Name="Tile" Background="{TemplateBinding Background}" CornerRadius="5">
                <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
              </Border>
              <ControlTemplate.Triggers>
                <Trigger Property="IsMouseOver" Value="True">
                  <Setter TargetName="Tile" Property="Background" Value="#557A9EC7"/>
                </Trigger>
                <Trigger Property="IsPressed" Value="True">
                  <Setter TargetName="Tile" Property="Opacity" Value="0.55"/>
                </Trigger>
              </ControlTemplate.Triggers>
            </ControlTemplate>
          </Setter.Value>
        </Setter>
      </Style>
    </Border.Resources>
    <Grid Background="Transparent">
      <Grid.RowDefinitions>
        <RowDefinition Height="24"/><RowDefinition/><RowDefinition Height="Auto"/>
      </Grid.RowDefinitions>
      <Grid>
        <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
          <TextBlock x:Name="Brand" Text="Triplus" VerticalAlignment="Center" FontSize="13" FontWeight="Bold" Margin="0,0,9,0"/>
          <Ellipse x:Name="Dot" Width="7" Height="7" Margin="0,0,6,0"/>
          <Border x:Name="SwitchBar" CornerRadius="7" Padding="2,1">
            <StackPanel Orientation="Horizontal">
              <Button x:Name="Five" Content="5h" FontFamily="Consolas, Cascadia Mono" FontWeight="Bold" Margin="0" Width="29" Height="19" ToolTip="五小时额度"/>
              <Button x:Name="Week" Content="周" FontFamily="Microsoft YaHei UI" Margin="1,0,0,0" Width="26" Height="19" ToolTip="每周额度"/>
            </StackPanel>
          </Border>
        </StackPanel>
        <StackPanel Orientation="Horizontal" HorizontalAlignment="Right">
          <Button x:Name="Pin" Content="&#xE718;" ToolTip="切换置顶"/>
          <Button x:Name="SizeButton" Content="&#xE73F;" ToolTip="切换完整与紧凑模式"/>
          <Button x:Name="Refresh" Content="&#xE72C;" ToolTip="刷新额度"/>
          <Button x:Name="Settings" Content="&#xE712;" ToolTip="设置"/>
          <Button x:Name="HideButton" Content="&#xE711;" ToolTip="收起到托盘"/>
        </StackPanel>
      </Grid>
      <Grid Grid.Row="1" Margin="0,4,0,2">
        <Grid.ColumnDefinitions><ColumnDefinition Width="Auto"/><ColumnDefinition/></Grid.ColumnDefinitions>
        <Grid x:Name="Dial" Width="112" Height="112" VerticalAlignment="Center" Margin="0,0,14,0">
          <Canvas x:Name="Rings" IsHitTestVisible="False"/>
          <TextBlock x:Name="Center" FontFamily="Consolas, Cascadia Mono, Microsoft YaHei UI" FontWeight="Bold"
                     HorizontalAlignment="Center" VerticalAlignment="Center"/>
        </Grid>
        <UniformGrid Grid.Column="1" Rows="3" Columns="1">
          <Grid>
            <Border x:Name="Swatch0" HorizontalAlignment="Left" VerticalAlignment="Center" Width="4" Height="24" CornerRadius="3"/>
            <StackPanel Margin="12,0,0,0" VerticalAlignment="Center" HorizontalAlignment="Left">
              <StackPanel Orientation="Horizontal">
                <TextBlock x:Name="Name0" Text="Neon" FontWeight="SemiBold"/>
                <TextBlock x:Name="Role0" Text="监管" FontSize="10" Margin="6,0,0,0" VerticalAlignment="Center"/>
              </StackPanel>
              <TextBlock x:Name="Meta0" FontFamily="Consolas, Cascadia Mono, Microsoft YaHei UI"
                         Width="107" FontSize="10" Margin="0,1,0,0" TextTrimming="CharacterEllipsis"/>
            </StackPanel>
            <TextBlock x:Name="Value0" FontFamily="Consolas, Cascadia Mono" FontSize="16" FontWeight="Bold"
                       HorizontalAlignment="Right" VerticalAlignment="Center"/>
          </Grid>
          <Grid>
            <Border x:Name="Swatch1" HorizontalAlignment="Left" VerticalAlignment="Center" Width="4" Height="24" CornerRadius="3"/>
            <StackPanel Margin="12,0,0,0" VerticalAlignment="Center" HorizontalAlignment="Left">
              <StackPanel Orientation="Horizontal">
                <TextBlock x:Name="Name1" Text="Opus" FontWeight="SemiBold"/>
                <TextBlock x:Name="Role1" Text="审核" FontSize="10" Margin="6,0,0,0" VerticalAlignment="Center"/>
              </StackPanel>
              <TextBlock x:Name="Meta1" FontFamily="Consolas, Cascadia Mono, Microsoft YaHei UI"
                         Width="107" FontSize="10" Margin="0,1,0,0" TextTrimming="CharacterEllipsis"/>
            </StackPanel>
            <TextBlock x:Name="Value1" FontFamily="Consolas, Cascadia Mono" FontSize="16" FontWeight="Bold"
                       HorizontalAlignment="Right" VerticalAlignment="Center"/>
          </Grid>
          <Grid>
            <Border x:Name="Swatch2" HorizontalAlignment="Left" VerticalAlignment="Center" Width="4" Height="24" CornerRadius="3"/>
            <StackPanel Margin="12,0,0,0" VerticalAlignment="Center" HorizontalAlignment="Left">
              <StackPanel Orientation="Horizontal">
                <TextBlock x:Name="Name2" Text="Codex" FontWeight="SemiBold"/>
                <TextBlock x:Name="Role2" Text="执行" FontSize="10" Margin="6,0,0,0" VerticalAlignment="Center"/>
              </StackPanel>
              <TextBlock x:Name="Meta2" FontFamily="Consolas, Cascadia Mono, Microsoft YaHei UI"
                         Width="107" FontSize="10" Margin="0,1,0,0" TextTrimming="CharacterEllipsis"/>
            </StackPanel>
            <TextBlock x:Name="Value2" FontFamily="Consolas, Cascadia Mono" FontSize="16" FontWeight="Bold"
                       HorizontalAlignment="Right" VerticalAlignment="Center"/>
          </Grid>
        </UniformGrid>
      </Grid>
      <Grid x:Name="Footer" Grid.Row="2" Height="22" TextElement.FontSize="10"
            TextElement.FontFamily="Consolas, Cascadia Mono, Microsoft YaHei UI">
        <StackPanel Orientation="Horizontal" VerticalAlignment="Bottom">
          <Border x:Name="ModelChip" CornerRadius="9" Padding="7,2"><TextBlock x:Name="Model" MaxWidth="120" TextTrimming="CharacterEllipsis"/></Border>
          <Border x:Name="CreditChip" CornerRadius="9" Padding="7,2" Margin="6,0,0,0"><TextBlock x:Name="Credits"/></Border>
        </StackPanel>
        <TextBlock x:Name="Clock" VerticalAlignment="Bottom" HorizontalAlignment="Right" Margin="0,0,0,2"/>
      </Grid>
    </Grid>
  </Border>
</Window>
'@

function Get-HudTheme {
    if ($Theme) { return $Theme }
    if ($offline) { return 'dark' }
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
    if ((Get-ItemProperty -LiteralPath $key -Name AppsUseLightTheme -ErrorAction SilentlyContinue).AppsUseLightTheme -eq 1) {
        return 'light'
    }
    return 'dark'
}

$palettes = [ordered]@{
    slate = @{ label = '雾蓝'
        dark = @{ rings = @('#527AB0','#7A9EC7','#ADC7E0'); active = '#364B65'; accent = '#B5D2EE' }
        light = @{ rings = @('#2E4F7A','#5275A6','#7D9EC4'); active = '#CDDEF2'; accent = '#365C8D' }
    }
    sage = @{ label = '松青'
        dark = @{ rings = @('#4D9170','#75B08F','#A8D1B8'); active = '#2C4639'; accent = '#9AC7AB' }
        light = @{ rings = @('#2B6B4D','#4D8C6B','#7AB08F'); active = '#CBE6D6'; accent = '#387A59' }
    }
    graphite = @{ label = '石墨'
        dark = @{ rings = @('#858C99','#ABB2BF','#D1D6E0'); active = '#393E47'; accent = '#C2C9D6' }
        light = @{ rings = @('#454D59','#707885','#9EA6B3'); active = '#DCE0E8'; accent = '#575E6B' }
    }
    plum = @{ label = '暮紫'
        dark = @{ rings = @('#8266AD','#A38AC7','#C7B3E0'); active = '#423557'; accent = '#BAA3D9' }
        light = @{ rings = @('#5E408A','#8063A8','#A68CC9'); active = '#DFD3F0'; accent = '#6E4F99' }
    }
    triband = @{ label = '三色'
        dark = @{ rings = @('#5785BF','#9E7DC2','#6BAD8F'); active = '#364B65'; accent = '#94B3D6' }
        light = @{ rings = @('#30598F','#78549E','#3D8263'); active = '#CDDEF2'; accent = '#4A73A3' }
    }
}

function Set-Colors {
    $mode = Get-HudTheme
    $tones = $palettes[$state.palette][$mode]
    if ($mode -eq 'light') {
        $script:colors = $tones + @{
            warn = '#B8782E'; critical = '#B84747'
            paper = '#F7F9FC'; edge = '#CFD9E6'; ink = '#17283D'; muted = '#54657C'
            tile = '#E8EDF4'
        }
    } else {
        $script:colors = $tones + @{
            warn = '#D19E61'; critical = '#CC6B6B'
            paper = '#181F2A'; edge = '#394656'; ink = '#EBF1FA'; muted = '#ADBCCF'
            tile = '#283240'
        }
    }
}

$script:brushCache = @{}
function Get-Brush([string]$hex) {
    if (-not $script:brushCache.ContainsKey($hex)) {
        $brush = [Windows.Media.BrushConverter]::new().ConvertFromString($hex)
        if ($brush.CanFreeze) { $brush.Freeze() }
        $script:brushCache[$hex] = $brush
    }
    return $script:brushCache[$hex]
}

function Add-Arc([double]$radius, [double]$percent, [double]$opacity) {
    if ($percent -le 0) { return }
    $figure = [Windows.Media.PathFigure]::new()
    $figure.StartPoint = [Windows.Point]::new($mid, ($mid - $radius))
    $figure.IsFilled = $false
    # Split at 180 degrees so a full circle never has coincident arc endpoints.
    $parts = if ($percent -gt 50) { @(50, $percent) } else { $percent }
    foreach ($end in $parts) {
        $angle = $end * [Math]::PI / 50
        $arc = [Windows.Media.ArcSegment]::new()
        $arc.Size = [Windows.Size]::new($radius, $radius)
        $arc.SweepDirection = 'Clockwise'
        $arc.Point = [Windows.Point]::new(($mid + $radius * [Math]::Sin($angle)), ($mid - $radius * [Math]::Cos($angle)))
        $figure.Segments.Add($arc)
    }
    $geometry = [Windows.Media.PathGeometry]::new()
    $geometry.Figures.Add($figure)
    $geometry.Freeze()
    $path = [Windows.Shapes.Path]::new()
    $path.Data = $geometry
    $path.Stroke = Get-Brush $tone
    $path.Opacity = $opacity
    $path.StrokeThickness = $stroke
    $path.StrokeStartLineCap = 'Round'
    $path.StrokeEndLineCap = 'Round'
    [void]$ui.Rings.Children.Add($path)
}

function Format-Percent($number) {
    if ($null -eq $number) { return '--' }
    return ([Math]::Round([double]$number).ToString() + '%')
}

function Update-Hud {
    $snap = $state.snapshot
    $small = $state.small
    $show = if ($small) { 'Collapsed' } else { 'Visible' }
    $window.Width = if ($small) { 248 } else { 332 }
    $window.Height = if ($small) { 139 } else { 198 }
    $window.Topmost = $state.pinned
    $ui.Surface.Padding = [Windows.Thickness]::new($(if ($small) { 10 } else { 12 }))
    $ui.Surface.Background = Get-Brush $colors.paper
    $ui.Surface.BorderBrush = Get-Brush $colors.edge
    $ui.Brand.Visibility = $show
    $ui.Brand.Foreground = Get-Brush $colors.ink
    $ui.Dot.Visibility = if ($small) { 'Visible' } else { 'Collapsed' }
    $ui.Dot.Fill = Get-Brush $colors.rings[1]
    $ui.Settings.Visibility = $show
    $ui.Footer.Visibility = $show
    $ui.SwitchBar.Background = Get-Brush $colors.tile
    foreach ($key in 'Five','Week','Pin','Refresh','HideButton','Settings','SizeButton') {
        $ui[$key].Foreground = Get-Brush $colors.muted
        $ui[$key].Background = Get-Brush $colors.tile
    }
    $selected = if ($state.week) { 'Week' } else { 'Five' }
    $ui[$selected].Background = Get-Brush $colors.active
    $ui[$selected].Foreground = Get-Brush $colors.ink
    if ($state.pinned) {
        $ui.Pin.Background = Get-Brush $colors.active
        $ui.Pin.Foreground = Get-Brush $colors.accent
    }
    $ui.SizeButton.Content = if ($small) { [char]0xE740 } else { [char]0xE73F }
    $ui.Center.Text = if ($state.week) { '周限' } else { '5h' }
    $ui.Center.FontSize = if ($small) { 10 } else { 12 }
    $ui.Center.Foreground = Get-Brush $colors.muted
    $mid = if ($small) { 43.0 } else { 56.0 }
    $stroke = if ($small) { 8.0 } else { 10.0 }
    $step = if ($small) { 11.5 } else { 14.5 }
    $ui.Dial.Width = $mid * 2
    $ui.Dial.Height = $mid * 2
    $ui.Dial.Margin = [Windows.Thickness]::new(0, 0, $(if ($small) { 12 } else { 14 }), 0)
    $ui.Rings.Children.Clear()
    $warn = $snap.routing.warn_threshold_pct
    $crit = $snap.routing.critical_threshold_pct
    if ($null -eq $warn) { $warn = 20 }
    if ($null -eq $crit) { $crit = 10 }
    $groups = @($snap.antigravity.gemini, $snap.antigravity.claude, $snap.codex.codex)
    $labels = @()
    for ($i = 0; $i -lt 3; $i++) {
        $group = $groups[$i]
        $ok = ($null -ne $group) -and $(if ($i -eq 2) { $snap.codex.ok } else { $snap.antigravity.ok })
        $active = if ($state.week) { $group.weekly } else { $group.five_hour }
        $secondary = if ($state.week) { $group.five_hour } else { $group.weekly }
        $prefix = if ($state.week) { '5h' } else { '周' }
        $pct = if ($ok) { $active.remaining_pct } else { $null }
        $label = Format-Percent $pct
        $labels += $label
        $tone = $colors.rings[$i]
        if (($snap -and !$ok) -or ($i -eq 2 -and $group.ordinary_usage_allowed -eq $false)) {
            $tone = $colors.critical
        } elseif ($null -eq $pct) { $tone = $colors.muted }
        elseif ($pct -le $crit) { $tone = $colors.critical }
        elseif ($pct -le $warn) { $tone = $colors.warn }

        $radius = $mid - $stroke / 2 - $i * $step
        Add-Arc $radius 100 0.18
        Add-Arc $radius ([Math]::Min(100.0, [double]$pct)) 1
        $ui["Swatch$i"].Background = Get-Brush $tone
        $ui["Swatch$i"].Height = if ($small) { 7 } else { 24 }
        $ui["Swatch$i"].Width = if ($small) { 7 } else { 4 }
        $ui["Name$i"].Foreground = Get-Brush $colors.ink
        $ui["Role$i"].Visibility = $show
        $ui["Role$i"].Foreground = Get-Brush $colors.muted
        $ui["Meta$i"].Visibility = $show
        $ui["Meta$i"].Foreground = Get-Brush $colors.muted
        $ui["Meta$i"].Text = if (!$snap) { '等待额度' } elseif (!$ok) { '读取失败' } else {
            $detail = "$prefix $(Format-Percent $secondary.remaining_pct)"
            if ($active.countdown) { $detail += " · $($active.countdown)" }
            $detail
        }
        $valTone = if ($small -and $tone -notin @($colors.warn,$colors.critical)) { $colors.ink } else { $tone }
        $ui["Value$i"].Foreground = Get-Brush $valTone
        $ui["Value$i"].FontSize = if ($small) { 14 } else { 16 }
        $ui["Value$i"].Text = if (!$small -and $null -ne $pct) { '{0:0.#}%' -f $pct } else { $label }
    }

    $ui.ModelChip.Background = Get-Brush $colors.tile
    $ui.Model.Foreground = Get-Brush $colors.muted
    $model = $snap.routing.agents.codex.recommended_high_model -replace '^gpt-', ''
    if (!$model) { $model = '--' }
    $ui.Model.Text = "高难 $model"
    $ui.CreditChip.Background = Get-Brush $colors.active
    $ui.Credits.Foreground = Get-Brush $colors.accent
    $credits = $snap.codex.codex.reset_credits_available
    if ($null -ne $credits -and [int]$credits -gt 0) {
        $ui.CreditChip.Visibility = 'Visible'
        $ui.Credits.Text = "券×$credits"
    } else {
        $ui.CreditChip.Visibility = 'Collapsed'
        $ui.Credits.Text = ''
    }
    $stamp = '--:--'
    if ($snap.collected_at_local -match '(\d\d:\d\d):\d\d') { $stamp = $Matches[1] }
    $period = if ($state.minutes) { "$($state.minutes)m" } else { '手动' }
    $ui.Clock.Foreground = Get-Brush $colors.muted
    $ui.Clock.Text = "$stamp · $period"
    $ui.Refresh.ToolTip = '立即刷新'
    if ($state.status) {
        $ui.Clock.Text = $state.status
        $ui.Refresh.ToolTip = $state.status
        $ui.Clock.Foreground = Get-Brush $colors.warn
        $ui.Refresh.Foreground = Get-Brush $colors.warn
        $ui.Dot.Fill = Get-Brush $colors.warn
    }
    if ($notifyIcon) {
        $notifyIcon.Text = 'Triplus · N {0} · O {1} · C {2}' -f $labels[0], $labels[1], $labels[2]
        $pinItem.Checked = $state.pinned
        foreach ($item in $paletteItems) { $item.Checked = $state.palette -eq $item.Tag }
        foreach ($item in $rateItems) { $item.Checked = $state.minutes -eq $item.Tag }
    }
}

function Export-Preview {
    # Detach the content so the offscreen render needs no HWND or message loop.
    $surface = $window.Content
    $window.Content = $null
    $size = [Windows.Size]::new($window.Width, $window.Height)
    $surface.Measure($size)
    $surface.Arrange([Windows.Rect]::new($size))
    $surface.UpdateLayout()
    $bitmap = [Windows.Media.Imaging.RenderTargetBitmap]::new(
        [int]$size.Width, [int]$size.Height, 96, 96, [Windows.Media.PixelFormats]::Pbgra32)
    $bitmap.Render($surface)
    $encoder = [Windows.Media.Imaging.PngBitmapEncoder]::new()
    $encoder.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($bitmap))
    $destination = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DumpPreview)
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination))
    $stream = [IO.File]::Create($destination)
    try { $encoder.Save($stream) } finally { $stream.Dispose() }
}

# Only this background pipeline launches the quota collector. All blocking waits
# and pipe reads happen here. A cancellation signal also covers window shutdown.
$collect = {
    param($source, $cancel)
    $ErrorActionPreference = 'Stop'
    $utf8 = [Text.UTF8Encoding]::new($false)
    $psi = [Diagnostics.ProcessStartInfo]::new()
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = $utf8
    $psi.StandardErrorEncoding = $utf8
    $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $psi.EnvironmentVariables['PYTHONUTF8'] = '1'
    $python = $env:TRIPLUS_HUD_PYTHON
    if (!$python) { $python = (Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source }
    if ($python -and (Test-Path -LiteralPath (Join-Path $source 'triplus\__main__.py'))) {
        $psi.FileName = $python
        $psi.WorkingDirectory = $source
        $psi.EnvironmentVariables['PYTHONPATH'] = $source
        $psi.Arguments = '-m triplus quota --json'
    } else {
        $psi.FileName = (Get-Command triplus.exe -CommandType Application | Select-Object -First 1).Source
        $psi.Arguments = 'quota --json'
    }

    if ($cancel.WaitOne(0)) { return }
    $child = [Diagnostics.Process]::Start($psi)
    try {
        $watch = [Diagnostics.Stopwatch]::StartNew()
        $stdout = $child.StandardOutput.ReadToEndAsync()
        $stderr = $child.StandardError.ReadToEndAsync()
        while (!$child.HasExited -or !$stdout.IsCompleted -or !$stderr.IsCompleted) {
            if ($watch.ElapsedMilliseconds -ge 25000) { throw 'timeout' }
            if ($cancel.WaitOne(40)) { return }
        }
        $stdout.GetAwaiter().GetResult()
    } finally {
        try {
            if (!$child.HasExited) {
                $kill = [Diagnostics.ProcessStartInfo]::new()
                $kill.FileName = Join-Path $env:SystemRoot 'System32\taskkill.exe'
                $kill.Arguments = "/T /F /PID $($child.Id)"
                $kill.UseShellExecute = $false
                $kill.CreateNoWindow = $true
                try {
                    $killer = [Diagnostics.Process]::Start($kill)
                    try { [void]$killer.WaitForExit(2000) } finally { $killer.Dispose() }
                } finally {
                    if (!$child.HasExited) { $child.Kill() }
                }
            }
        } finally { $child.Dispose() }
    }
}

function Set-NextRefresh {
    $state.next = if ($state.minutes) { [datetime]::UtcNow.AddMinutes($state.minutes) } else { [datetime]::MaxValue }
}

function Start-Refresh {
    if ($jobHandle -or $SnapshotJson) { return }
    $state.status = '刷新中…'
    $ui.Refresh.IsEnabled = $false
    $script:worker = [PowerShell]::Create()
    [void]$worker.AddScript($collect.ToString()).AddArgument($source).AddArgument($cancel)
    $script:jobHandle = $worker.BeginInvoke()
    Update-Hud
}

function Complete-Refresh {
    try {
        $result = $worker.EndInvoke($jobHandle)
        $json = [string]$result[0]
        $snap = ConvertFrom-Json -InputObject $json
        if (!$snap.antigravity -or !$snap.codex) { throw 'Invalid snapshot' }
        $state.snapshot = $snap
        $state.status = ''
    } catch {
        $state.status = if ($_.Exception.Message -like '*timeout*') { '刷新超时' } else { '刷新失败' }
    } finally {
        $worker.Dispose()
        $script:worker = $null
        $script:jobHandle = $null
        $ui.Refresh.IsEnabled = $true
        Set-NextRefresh
    }
    Update-Hud
}

function Save-Preferences {
    try {
        $prefs = @{
            left = $window.Left; top = $window.Top; small = $state.small; week = $state.week
            pinned = $state.pinned; minutes = $state.minutes; palette = $state.palette
        }
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($prefsFile))
        [IO.File]::WriteAllText($prefsFile, ($prefs | ConvertTo-Json -Compress), [Text.UTF8Encoding]::new($false))
    } catch { Write-Warning '无法保存浮窗偏好。' }
}

function Restore-Preferences {
    if (!(Test-Path -LiteralPath $prefsFile -PathType Leaf)) { return }
    try {
        $prefs = [IO.File]::ReadAllText($prefsFile) | ConvertFrom-Json
        foreach ($key in 'small','week','pinned') {
            if ($prefs.$key -is [bool]) { $state[$key] = $prefs.$key }
        }
        if ($prefs.palette -is [string] -and $palettes.Contains($prefs.palette)) {
            $state.palette = $prefs.palette
        }
        if ($null -ne $prefs.minutes -and $prefs.minutes -in @(0,1,5,15)) { $state.minutes = [int]$prefs.minutes }
        if ($null -ne $prefs.left -and $null -ne $prefs.top) {
            $window.Left = [double]$prefs.left
            $window.Top = [double]$prefs.top
        }
    } catch { Write-Warning '忽略无法读取的浮窗偏好。' }
}

function Limit-Position {
    # Screen coordinates are pixels. Window.Left/Top and the HUD size are DIPs.
    $src = [Windows.PresentationSource]::FromVisual($window)
    $sx = if ($src -and $src.CompositionTarget) { $src.CompositionTarget.TransformToDevice.M11 } else { 1.0 }
    $sy = if ($src -and $src.CompositionTarget) { $src.CompositionTarget.TransformToDevice.M22 } else { 1.0 }
    $point = [Drawing.Point]::new([int]($window.Left * $sx), [int]($window.Top * $sy))
    $area = [Windows.Forms.Screen]::FromPoint($point).WorkingArea
    $window.Left = [Math]::Max(($area.Left / $sx), [Math]::Min($window.Left, ($area.Right / $sx - $window.Width)))
    $window.Top = [Math]::Max(($area.Top / $sy), [Math]::Min($window.Top, ($area.Bottom / $sy - $window.Height)))
}

function New-RingIcon {
    # Build an in-memory single-image ICO. No native HICON is borrowed or leaked.
    $bmp = [Drawing.Bitmap]::new(32, 32)
    $graphics = [Drawing.Graphics]::FromImage($bmp)
    $stream = [IO.MemoryStream]::new()
    $writer = [IO.BinaryWriter]::new($stream)
    try {
        $graphics.SmoothingMode = 'AntiAlias'
        for ($i = 0; $i -lt 3; $i++) {
            $pen = [Drawing.Pen]::new([Drawing.ColorTranslator]::FromHtml($colors.rings[$i]), 3)
            $offset = 2 + $i * 5
            $side = 28 - $i * 10
            try { $graphics.DrawEllipse($pen, $offset, $offset, $side, $side) } finally { $pen.Dispose() }
        }
        # ICONDIR, ICONDIRENTRY and 32-bit BITMAPINFOHEADER (XOR + AND mask).
        $writer.Write([byte[]]@(0,0,1,0,1,0,32,32,0,0,1,0,32,0))
        $writer.Write([int](40 + 4096 + 128))
        $writer.Write([int]22)
        foreach ($field in 40,32,64,2097153,0,4096,0,0,0,0) { $writer.Write([int]$field) }
        for ($y = 31; $y -ge 0; $y--) {
            for ($x = 0; $x -lt 32; $x++) { $writer.Write($bmp.GetPixel($x,$y).ToArgb()) }
        }
        $writer.Write([byte[]]::new(128))
        $stream.Position = 0
        $raw = [Drawing.Icon]::new($stream)
        try { return $raw.Clone() } finally { $raw.Dispose() }
    } finally {
        $writer.Dispose()
        $stream.Dispose()
        $graphics.Dispose()
        $bmp.Dispose()
    }
}

function Toggle-Window {
    if ($window.IsVisible) { $window.Hide() }
    else { $window.Show(); Limit-Position; [void]$window.Activate() }
}

function Toggle-Pin {
    $state.pinned = !$state.pinned
    Update-Hud
    Save-Preferences
}

function Update-Appearance {
    Set-Colors
    $oldIcon = $script:icon
    $script:icon = New-RingIcon
    $notifyIcon.Icon = $icon
    $oldIcon.Dispose()
    Update-Hud
}

function Open-Studio {
    try {
        $psi = [Diagnostics.ProcessStartInfo]::new()
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
        $psi.EnvironmentVariables['PYTHONUTF8'] = '1'
        $python = $env:TRIPLUS_HUD_PYTHON
        if (!$python) { $python = (Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source }
        if ($python -and (Test-Path -LiteralPath (Join-Path $source 'triplus\__main__.py'))) {
            $psi.FileName = $python
            $psi.WorkingDirectory = $source
            $psi.EnvironmentVariables['PYTHONPATH'] = $source
            $psi.Arguments = '-m triplus app --browser'
        } else {
            $psi.FileName = (Get-Command triplus.exe -CommandType Application | Select-Object -First 1).Source
            $psi.Arguments = 'app --browser'
        }
        $proc = [Diagnostics.Process]::Start($psi)
        if ($proc) { $proc.Dispose() }
    } catch { Write-Warning '无法打开 Triplus 工作台。' }
}

function Initialize-Tray {
    $script:menu = [Windows.Forms.ContextMenuStrip]::new()
    $studio = $menu.Items.Add('打开 Triplus 工作台…')
    $studio.add_Click({ Open-Studio })
    [void]$menu.Items.Add([Windows.Forms.ToolStripSeparator]::new())
    $toggle = $menu.Items.Add('显示 / 隐藏浮窗')
    $toggle.add_Click({ Toggle-Window })
    $refreshItem = $menu.Items.Add('立即刷新')
    $refreshItem.add_Click({ Start-Refresh })
    $script:pinItem = $menu.Items.Add('置顶')
    $pinItem.add_Click({ Toggle-Pin })
    $paletteMenu = $menu.Items.Add('配色主题')
    $script:paletteItems = foreach ($key in $palettes.Keys) {
        $entry = $paletteMenu.DropDownItems.Add($palettes[$key].label)
        $entry.Tag = $key
        $entry.add_Click({
            param($sender, $eventArgs)
            $state.palette = $sender.Tag
            Update-Appearance
            Save-Preferences
        })
        $entry
    }
    $rates = $menu.Items.Add('自动刷新')
    $script:rateItems = foreach ($minutes in 1,5,15,0) {
        $caption = if ($minutes) { "每 $minutes 分钟" } else { '仅手动' }
        $entry = $rates.DropDownItems.Add($caption)
        $entry.Tag = $minutes
        $entry.add_Click({
            param($sender, $eventArgs)
            $state.minutes = [int]$sender.Tag
            Set-NextRefresh
            Update-Hud
            Save-Preferences
        })
        $entry
    }
    [void]$menu.Items.Add([Windows.Forms.ToolStripSeparator]::new())
    $quit = $menu.Items.Add('退出 Triplus HUD')
    $quit.add_Click({ $window.Close() })
    $script:notifyIcon = [Windows.Forms.NotifyIcon]::new()
    $script:icon = New-RingIcon
    $notifyIcon.Icon = $icon
    $notifyIcon.ContextMenuStrip = $menu
    $notifyIcon.add_MouseClick({
        param($sender, $eventArgs)
        if ($eventArgs.Button -eq [Windows.Forms.MouseButtons]::Left) { Toggle-Window }
    })
    $notifyIcon.Visible = $true
}

function Connect-Controls {
    $window.add_MouseLeftButtonDown({
        param($sender, $eventArgs)
        if ($eventArgs.LeftButton -eq 'Pressed') {
            try { $window.DragMove() } catch [InvalidOperationException] { return }
            Limit-Position
            Save-Preferences
        }
    })
    $ui.Five.add_Click({ $state.week = $false; Update-Hud; Save-Preferences })
    $ui.Week.add_Click({ $state.week = $true; Update-Hud; Save-Preferences })
    $ui.Pin.add_Click({ Toggle-Pin })
    $ui.SizeButton.add_Click({
        $state.small = !$state.small
        Update-Hud
        Limit-Position
        Save-Preferences
    })
    $ui.Refresh.add_Click({ Start-Refresh })
    $ui.Settings.add_Click({ $menu.Show([Windows.Forms.Cursor]::Position) })
    $ui.HideButton.add_Click({ $window.Hide() })
    $window.add_Closed({
        $cancel.Set() | Out-Null
        $window.Dispatcher.BeginInvokeShutdown([Windows.Threading.DispatcherPriority]::Normal)
    })
}

function Invoke-Tick {
    if ($jobHandle -and $jobHandle.IsCompleted) { Complete-Refresh }
    if (!$jobHandle -and [datetime]::UtcNow -ge $state.next) { Start-Refresh }
    if ($subscription) {
        $events = Get-Event -SourceIdentifier $eventId -ErrorAction SilentlyContinue
        if ($events) {
            Remove-Event -SourceIdentifier $eventId -ErrorAction SilentlyContinue
            Update-Appearance
        }
    }
}

try {
    if (($Compact -and $Expanded) -or ($FiveHour -and $Weekly)) { throw '浮窗模式参数冲突。' }
    if (!$offline) {
        $mutex = [Threading.Mutex]::new($false, 'Local\io.github.triplus.hud')
        try { $ownsMutex = $mutex.WaitOne(0) }
        catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
        if (!$ownsMutex) { return }
    }
    try { [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false) } catch [IO.IOException] { }
    Add-Type -AssemblyName @('PresentationFramework','PresentationCore','WindowsBase','System.Windows.Forms','System.Drawing')
    $window = [Windows.Markup.XamlReader]::Parse($xaml)
    $ui = @{}
    foreach ($match in [regex]::Matches($xaml, 'x:Name="(\w+)"')) {
        $key = $match.Groups[1].Value
        $ui[$key] = $window.FindName($key)
    }
    if (!$offline) {
        $prefsFile = Join-Path $env:LOCALAPPDATA 'triplus\hud-prefs.json'
        $window.Left = [Windows.SystemParameters]::WorkArea.Right - 360
        $window.Top = [Windows.SystemParameters]::WorkArea.Top + 24
        Restore-Preferences
    }
    if ($Palette) { $state.palette = $Palette }
    if ($Compact -or $Expanded) { $state.small = [bool]$Compact }
    if ($Weekly -or $FiveHour) { $state.week = [bool]$Weekly }
    if ($SnapshotJson) {
        $state.snapshot = Get-Content -LiteralPath $SnapshotJson -Raw -Encoding UTF8 | ConvertFrom-Json
        if (!$state.snapshot.antigravity -or !$state.snapshot.codex) { throw '无效的 Triplus 额度快照。' }
    }
    Set-Colors
    if ($offline) {
        Update-Hud
        if ($DumpPreview) { Export-Preview }
        exit 0
    }

    $cancel = [Threading.ManualResetEvent]::new($false)
    Initialize-Tray
    Connect-Controls
    if (!$Theme) {
        # Queue the static event for the Dispatcher. Never run PS on a SystemEvents thread.
        Register-ObjectEvent -InputObject ([Microsoft.Win32.SystemEvents]) -EventName UserPreferenceChanged -SourceIdentifier $eventId | Out-Null
        $subscription = $true
    }
    Update-Hud
    $window.Show()
    Limit-Position
    if ($Palette) { Save-Preferences }
    $timer = [Windows.Threading.DispatcherTimer]::new()
    $timer.Interval = [TimeSpan]::FromMilliseconds(250)
    $timer.add_Tick({ Invoke-Tick })
    $timer.Start()
    Start-Refresh
    [Windows.Threading.Dispatcher]::Run()
} catch {
    Write-Warning "Triplus HUD：$($_.Exception.Message) 请改用 triplus dashboard 或 triplus quota --summary。"
    exit 1
} finally {
    if ($timer) { $timer.Stop() }
    if ($cancel) { [void]$cancel.Set() }
    if ($notifyIcon) {
        $notifyIcon.Visible = $false
        $notifyIcon.Dispose()
    }
    if ($subscription) {
        Unregister-Event -SourceIdentifier $eventId -ErrorAction SilentlyContinue
        Remove-Event -SourceIdentifier $eventId -ErrorAction SilentlyContinue
    }
    if ($menu) { $menu.Dispose() }
    if ($icon) { $icon.Dispose() }
    if ($worker) {
        if ($jobHandle) {
            try { [void]$worker.EndInvoke($jobHandle) } catch { }
        }
        $worker.Dispose()
    }
    if ($cancel) { $cancel.Dispose() }
    if ($mutex) {
        if ($ownsMutex) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}
