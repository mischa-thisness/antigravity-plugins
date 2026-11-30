param(
    [ValidateSet("status", "pin_mic", "disable_hfp", "set_output")]
    [string]$Action = "status",
    [string]$MicMatch = "",
    [string]$OutMatch = "",
    [string]$DevicePattern = "WH-1000XM4|AirPods|Bose|Beats|Hands-Free|HFP"
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

public static class CoreAudioHelper {
    public enum EDataFlow { eRender = 0, eCapture = 1, eAll = 2 }
    public enum ERole { eConsole = 0, eMultimedia = 1, eCommunications = 2 }
    private const uint DEVICE_STATE_ACTIVE = 0x00000001;

    [StructLayout(LayoutKind.Sequential)]
    public struct PROPERTYKEY {
        public Guid fmtid;
        public uint pid;
    }

    [StructLayout(LayoutKind.Explicit)]
    public struct PROPVARIANT {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr pwszVal;
    }

    [ComImport, Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IPropertyStore {
        int GetCount(out uint cProps);
        int GetAt(uint iProp, out PROPERTYKEY pkey);
        int GetValue(ref PROPERTYKEY key, out PROPVARIANT pv);
    }

    [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IAudioEndpointVolume {
        int RegisterControlChangeNotify(IntPtr pNotify);
        int UnregisterControlChangeNotify(IntPtr pNotify);
        int GetChannelCount(out uint pnChannelCount);
        int SetMasterVolumeLevel(float fLevelDB, Guid pguidEventContext);
        int SetMasterVolumeLevelScalar(float fLevel, Guid pguidEventContext);
        int GetMasterVolumeLevel(out float pfLevelDB);
        int GetMasterVolumeLevelScalar(out float pfLevel);
        int SetChannelVolumeLevel(uint nChannel, float fLevelDB, Guid pguidEventContext);
        int SetChannelVolumeLevelScalar(uint nChannel, float fLevel, Guid pguidEventContext);
        int GetChannelVolumeLevel(uint nChannel, out float pfLevelDB);
        int GetChannelVolumeLevelScalar(uint nChannel, out float pfLevel);
        int SetMute([MarshalAs(UnmanagedType.Bool)] bool bMute, Guid pguidEventContext);
        int GetMute([MarshalAs(UnmanagedType.Bool)] out bool pbMute);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IMMDevice {
        int Activate(ref Guid iid, uint dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
        int OpenPropertyStore(uint stgmAccess, out IPropertyStore ppProperties);
        int GetId([MarshalAs(UnmanagedType.LPWStr)] out string ppstrId);
        int GetState(out uint pdwState);
    }

    [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IMMDeviceCollection {
        int GetCount(out uint pcDevices);
        int Item(uint nDevice, out IMMDevice ppDevice);
    }

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IMMDeviceEnumerator {
        int EnumAudioEndpoints(EDataFlow dataFlow, uint dwStateMask, out IMMDeviceCollection ppDevices);
        int GetDefaultAudioEndpoint(EDataFlow dataFlow, ERole role, out IMMDevice ppEndpoint);
    }

    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    public class MMDeviceEnumeratorCom {}

    [ComImport, Guid("f8679f50-850a-41cf-9c72-430f290290c8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IPolicyConfig {
        int GetMixFormat(string pszDeviceName, IntPtr ppFormat);
        int GetDeviceFormat(string pszDeviceName, int bDefault, IntPtr ppFormat);
        int ResetDeviceFormat(string pszDeviceName);
        int SetDeviceFormat(string pszDeviceName, IntPtr pEndpointFormat, IntPtr mixFormat);
        int GetProcessingPeriod(string pszDeviceName, int bDefault, IntPtr pmftDefaultPeriod, IntPtr pmftMinimumPeriod);
        int SetProcessingPeriod(string pszDeviceName, IntPtr pmftPeriod);
        int GetShareMode(string pszDeviceName, IntPtr pMode);
        int SetShareMode(string pszDeviceName, IntPtr mode);
        int GetPropertyValue(string pszDeviceName, int bFxStore, IntPtr key, IntPtr pv);
        int SetPropertyValue(string pszDeviceName, int bFxStore, IntPtr key, IntPtr pv);
        int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, ERole role);
        int SetEndpointVisibility([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, [MarshalAs(UnmanagedType.Bool)] bool bVisible);
    }

    [ComImport, Guid("870af99c-171d-4f9e-af0d-e63df40c2bc9")]
    public class PolicyConfigClient {}

    [DllImport("ole32.dll")]
    private static extern int PropVariantClear(ref PROPVARIANT pvar);

    private static readonly PROPERTYKEY PKEY_Device_FriendlyName = new PROPERTYKEY {
        fmtid = new Guid("a45c254e-df1c-4efd-8020-67d146a850e0"),
        pid = 14
    };

    public class EndpointInfo {
        public string id;
        public string name;
        public int volume_pct;
        public bool muted;
    }

    private static EndpointInfo Describe(IMMDevice dev) {
        if (dev == null) return null;
        string id;
        dev.GetId(out id);
        string name = id;
        try {
            IPropertyStore store;
            if (dev.OpenPropertyStore(0, out store) == 0 && store != null) {
                var key = PKEY_Device_FriendlyName;
                PROPVARIANT pv;
                if (store.GetValue(ref key, out pv) == 0) {
                    if (pv.vt == 31 && pv.pwszVal != IntPtr.Zero) {
                        name = Marshal.PtrToStringUni(pv.pwszVal);
                    }
                    PropVariantClear(ref pv);
                }
            }
        } catch {}

        int volPct = -1;
        bool muted = false;
        try {
            Guid iidVol = typeof(IAudioEndpointVolume).GUID;
            object obj;
            if (dev.Activate(ref iidVol, 23, IntPtr.Zero, out obj) == 0 && obj != null) {
                var vol = (IAudioEndpointVolume)obj;
                float scalar;
                if (vol.GetMasterVolumeLevelScalar(out scalar) == 0) {
                    volPct = (int)Math.Round(scalar * 100.0);
                }
                vol.GetMute(out muted);
            }
        } catch {}

        return new EndpointInfo { id = id, name = name, volume_pct = volPct, muted = muted };
    }

    public static EndpointInfo GetDefault(int flow, int role) {
        try {
            var en = (IMMDeviceEnumerator)(new MMDeviceEnumeratorCom());
            IMMDevice dev;
            if (en.GetDefaultAudioEndpoint((EDataFlow)flow, (ERole)role, out dev) == 0) {
                return Describe(dev);
            }
        } catch {}
        return null;
    }

    public static List<EndpointInfo> ListActive(int flow) {
        var list = new List<EndpointInfo>();
        try {
            var en = (IMMDeviceEnumerator)(new MMDeviceEnumeratorCom());
            IMMDeviceCollection col;
            if (en.EnumAudioEndpoints((EDataFlow)flow, DEVICE_STATE_ACTIVE, out col) == 0 && col != null) {
                uint count;
                col.GetCount(out count);
                for (uint i = 0; i < count; i++) {
                    IMMDevice dev;
                    if (col.Item(i, out dev) == 0 && dev != null) {
                        list.Add(Describe(dev));
                    }
                }
            }
        } catch {}
        return list;
    }

    public static bool SetDefaultAllRoles(string deviceId) {
        var pc = (IPolicyConfig)(new PolicyConfigClient());
        int hr0 = pc.SetDefaultEndpoint(deviceId, ERole.eConsole);
        int hr1 = pc.SetDefaultEndpoint(deviceId, ERole.eMultimedia);
        int hr2 = pc.SetDefaultEndpoint(deviceId, ERole.eCommunications);
        return (hr0 == 0 && hr1 == 0 && hr2 == 0);
    }
}
"@

function Get-AudioSnapshot([string]$Pat) {
    $defRender = @{
        console        = [CoreAudioHelper]::GetDefault(0, 0)
        multimedia     = [CoreAudioHelper]::GetDefault(0, 1)
        communications = [CoreAudioHelper]::GetDefault(0, 2)
    }
    $defCapture = @{
        console        = [CoreAudioHelper]::GetDefault(1, 0)
        multimedia     = [CoreAudioHelper]::GetDefault(1, 1)
        communications = [CoreAudioHelper]::GetDefault(1, 2)
    }
    $activeRender  = @([CoreAudioHelper]::ListActive(0))
    $activeCapture = @([CoreAudioHelper]::ListActive(1))

    $btConnected = $false
    foreach ($d in $activeRender) {
        if ($d.name -match $Pat) { $btConnected = $true; break }
    }
    $hfpRisk = $false
    foreach ($roleKey in @("console", "multimedia", "communications")) {
        $c = $defCapture[$roleKey]
        if ($c -and ($c.name -match $Pat)) { $hfpRisk = $true; break }
    }

    return @{
        ok                             = $true
        source                         = "bundled_windows_audio_guard"
        default_render                 = $defRender
        default_capture                = $defCapture
        active_render                  = $activeRender
        active_capture                 = $activeCapture
        bluetooth_headphones_connected = $btConnected
        hfp_degradation_risk           = $hfpRisk
    }
}

$snap = Get-AudioSnapshot $DevicePattern

if ($Action -eq "status") {
    $snap | ConvertTo-Json -Depth 6 -Compress
    exit 0
}

if ($Action -eq "pin_mic" -or $Action -eq "disable_hfp") {
    $chosen = $null
    if ($MicMatch) {
        $chosen = $snap.active_capture | Where-Object { $_.name -like "*$MicMatch*" } | Select-Object -First 1
    } else {
        $chosen = $snap.active_capture | Where-Object { $_.name -match "Realtek" -and $_.name -notmatch $DevicePattern } | Select-Object -First 1
        if (-not $chosen) {
            $chosen = $snap.active_capture | Where-Object { $_.name -notmatch $DevicePattern } | Select-Object -First 1
        }
    }
    if (-not $chosen) {
        @{ ok = $false; error = "No non-Bluetooth microphone found matching '$MicMatch'." } | ConvertTo-Json -Compress
        exit 1
    }
    $pinned = [CoreAudioHelper]::SetDefaultAllRoles($chosen.id)
    $after = Get-AudioSnapshot $DevicePattern
    $after["action"] = $Action
    $after["pinned_mic"] = $chosen.name
    $after["pin_ok"] = $pinned
    $after | ConvertTo-Json -Depth 6 -Compress
    exit 0
}

if ($Action -eq "set_output") {
    if (-not $OutMatch) {
        @{ ok = $false; error = "OutMatch is required for set_output." } | ConvertTo-Json -Compress
        exit 1
    }
    $chosen = $snap.active_render | Where-Object { $_.name -like "*$OutMatch*" } | Select-Object -First 1
    if (-not $chosen) {
        @{ ok = $false; error = "No playback device found matching '$OutMatch'." } | ConvertTo-Json -Compress
        exit 1
    }
    $switched = [CoreAudioHelper]::SetDefaultAllRoles($chosen.id)
    $after = Get-AudioSnapshot $DevicePattern
    $after["action"] = "set_output"
    $after["selected_output"] = $chosen.name
    $after["switch_ok"] = $switched
    $after | ConvertTo-Json -Depth 6 -Compress
    exit 0
}
