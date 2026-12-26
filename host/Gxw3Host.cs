// Gxw3Host: x86 .NET Framework 4.x COM host for the GX Works3 Open Interface
// (GXW3Call.dll). One process keeps the COM objects alive and answers
// newline-delimited JSON over a loopback TCP socket.
//
// Build (x86): csc.exe /nologo /target:exe /platform:x86 /unsafe /optimize+ ^
//   /reference:System.Web.Extensions.dll /out:bin\Gxw3Host.exe host\Gxw3Host.cs

using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using CT = System.Runtime.InteropServices.ComTypes;

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        if (IntPtr.Size != 4)
        {
            Console.Error.WriteLine("Gxw3Host must run as a 32-bit (x86) process.");
            return 2;
        }
        int port = 0;
        string dll = null;
        string selftest = null;
        string listenFile = null;
        string token = null;
        bool reaccept = false;
        for (int i = 0; i < args.Length; i++)
        {
            if (args[i] == "--connect" && i + 1 < args.Length) port = int.Parse(args[++i]);
            else if (args[i] == "--listen" && i + 1 < args.Length) listenFile = args[++i];
            else if (args[i] == "--dll" && i + 1 < args.Length) dll = args[++i];
            else if (args[i] == "--selftest" && i + 1 < args.Length) selftest = args[++i];
            else if (args[i] == "--token" && i + 1 < args.Length) token = args[++i];
            else if (args[i] == "--reaccept") reaccept = true;
            else if (args[i] == "--version") { Console.WriteLine("gxw3host 0.1 (x86)"); return 0; }
        }
        if (port <= 0 && selftest == null && listenFile == null)
        {
            Console.Error.WriteLine("usage: Gxw3Host.exe --connect PORT | --listen PORTFILE --token TOKEN [--reaccept] [--dll PATH]");
            return 2;
        }
        // A listening host is reachable by any local process; it must not accept a
        // connection without the per-launch token (gx3ctl.ps1 generates it).  The
        // --connect mode talks to a private listener created by the Python client.
        if (listenFile != null && string.IsNullOrEmpty(token))
        {
            Console.Error.WriteLine("--listen requires --token");
            return 2;
        }
        if (reaccept && listenFile == null)
        {
            Console.Error.WriteLine("--reaccept requires --listen");
            return 2;
        }
        System.Net.Sockets.TcpListener listener = null;
        Core core = null;
        TcpClient client = null;
        try
        {
            core = new Core(dll);
            if (selftest != null)
            {
                string result;
                try { result = core.Handle("{\"op\":\"catalog\"}"); }
                catch (Exception e) { result = Core.ErrorJson(e); }
                Console.OutputEncoding = new UTF8Encoding(false);
                Console.WriteLine(result);
                core.Dispose();
                return 0;
            }
            if (listenFile != null)
            {
                listener = new System.Net.Sockets.TcpListener(System.Net.IPAddress.Loopback, 0);
                listener.Start();
                int listenPort = ((System.Net.IPEndPoint)listener.LocalEndpoint).Port;
                File.WriteAllText(listenFile, listenPort.ToString(System.Globalization.CultureInfo.InvariantCulture), new UTF8Encoding(false));
                listener.Server.ReceiveTimeout = 0;
                // Default: one client only (gx3ctl.ps1 wrapper semantics).  With
                // --reaccept the host keeps listening and accepts a fresh
                // authenticated client after its current client disconnects, so
                // a restarted session daemon can re-attach the still-open host
                // (the COM project handles live in this process).
                while (true)
                {
                    client = listener.AcceptTcpClient();
                    client.NoDelay = true;
                    bool authed;
                    bool shouldExit = false;
                    try
                    {
                        shouldExit = ServeClient(core, client, token, out authed);
                    }
                    catch (Exception)
                    {
                        // A client that disconnects abruptly (e.g. a killed
                        // session daemon) surfaces as IOException / reset
                        // instead of a clean EOF.  In --reaccept mode that must
                        // not kill the host: drop this client and wait for the
                        // next authenticated one so the orphan host can be
                        // re-attached.  The single-client wrapper mode keeps the
                        // old fail-fast behaviour.
                        if (!reaccept) throw;
                        authed = true;
                        shouldExit = false;
                    }
                    try { client.Close(); } catch { }
                    client = null;
                    if (!authed)
                    {
                        if (reaccept) continue;
                        return 3;
                    }
                    if (shouldExit || !reaccept) break;
                }
                listener.Stop();
                listener = null;
            }
            else
            {
                client = new TcpClient();
                client.NoDelay = true;
                client.Connect("127.0.0.1", port);
                bool authed;
                ServeClient(core, client, null, out authed);
                try { client.Close(); } catch { }
                client = null;
            }
        }
        catch (Exception e)
        {
            Console.Error.WriteLine(e);
            return 1;
        }
        finally
        {
            if (listener != null) { try { listener.Stop(); } catch { } }
            if (core != null) core.Dispose();
            if (client != null) client.Close();
        }
        return 0;
    }

    // Serve one client connection until it disconnects or asks the host to
    // shut down.  Returns true when the host must exit.  A listening host
    // requires {"op":"hello","token":"..."} as its first line; Core.Hello
    // builds the reply and sets authed=false on a bad token.
    private static bool ServeClient(Core core, TcpClient client, string token, out bool authed)
    {
        authed = true;
        using (NetworkStream net = client.GetStream())
        using (StreamReader reader = new StreamReader(net, new UTF8Encoding(false)))
        using (StreamWriter writer = new StreamWriter(net, new UTF8Encoding(false)))
        {
            writer.AutoFlush = true;
            if (token != null)
            {
                string hello = reader.ReadLine();
                writer.WriteLine(core.Hello(hello, token, out authed));
                if (!authed) return false;
            }
            string line;
            while ((line = reader.ReadLine()) != null)
            {
                string response;
                try { response = core.Handle(line); }
                catch (Exception e) { response = Core.ErrorJson(e); }
                writer.WriteLine(response);
                if (core.ShouldExit) return true;
            }
        }
        return false;
    }
}

internal sealed unsafe class Core : IDisposable
{
    private const uint CLSCTX_INPROC_SERVER = 1;

    private const string ProductClsid = "8da501e2-a5c2-48f5-9e18-b396fe88c5dc";
    private const string ProductIid = "7ad9a457-0428-4b0d-9bb0-7dd3267821f6";
    private const string ProjectClsid = "b8fb0f14-3102-4c45-bc50-ddd931402475";
    private const string ProjectIid = "e08d3c60-12e5-4f3c-9a79-315cfbfe3389";
    private const string SessionClsid = "6896a2ff-5f4e-4540-a167-00e220c5a521";
    private const string SessionIid = "7ecae380-ec16-4562-a71b-3046455b5a7c";
    private const string ViewClsid = "9b637eca-ad0c-44a8-a8dc-8d84aa631894";
    private const string ViewIid = "8bc7e5ad-7b5d-443d-8bd7-08a098327080";
    private const string CommClsid = "59f35404-36d9-4291-92de-1e8f5f540f13";
    private const string CommIid = "69f228f8-5ec3-4dc6-b870-63dc1a258aee";

    private static readonly JavaScriptSerializer Jsoner = new JavaScriptSerializer();
    private readonly JavaScriptSerializer json = new JavaScriptSerializer();
    private readonly string dllPath;
    private readonly Dictionary<string, Dictionary<string, int>> offsets =
        new Dictionary<string, Dictionary<string, int>>(StringComparer.Ordinal);

    private IntPtr product = IntPtr.Zero, project = IntPtr.Zero, session = IntPtr.Zero,
        view = IntPtr.Zero, communication = IntPtr.Zero;
    private readonly List<string> openIds = new List<string>();
    private readonly HashSet<string> attachedIds = new HashSet<string>(StringComparer.Ordinal);
    private List<SeriesInfo> catalog;
    public bool ShouldExit;

    // ---------------- COM interop ----------------

    [DllImport("ole32.dll")]
    private static extern int CoCreateInstance(ref Guid clsid, IntPtr outer, uint context, ref Guid iid, out IntPtr instance);

    [DllImport("oleaut32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int LoadTypeLibEx(string path, int kind, out CT.ITypeLib library);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int InitExDelegate(IntPtr self, IntPtr sender, IntPtr culture);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetVersionDelegate(IntPtr self, out int version);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ListCatalogDelegate(IntPtr self, byte* id, ushort timeout, out uint count, out IntPtr rows, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ListKeyedDelegate(IntPtr self, byte* id, uint key, ushort timeout, out uint count, out IntPtr rows, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int CreateProjectDelegate(IntPtr self, IntPtr path, IntPtr title, int saveType, uint series, uint cpu, uint language, ushort timeout, int ui, byte* id, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int OpenProjectDelegate(IntPtr self, IntPtr path, ushort timeout, int ui, byte* id, ref int readOnly, out int code);
    private delegate int AttachProjectDelegate(IntPtr self, IntPtr path, byte* id, out int readOnly, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int CloseProjectDelegate(IntPtr self, byte* id, int option, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int SaveProjectDelegate(IntPtr self, byte* id, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int SaveAsProjectDelegate(IntPtr self, byte* id, IntPtr path, IntPtr title, int saveType, int inherit, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetTextDelegate(IntPtr self, byte* id, out IntPtr text, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetFlagDelegate(IntPtr self, byte* id, out int value, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetPlcTypeDelegate(IntPtr self, byte* id, out uint plcType, out uint series, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetNamesDelegate(IntPtr self, byte* id, int filter, out uint count, out IntPtr rows, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetNamesSimpleDelegate(IntPtr self, byte* id, out uint count, out IntPtr rows, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ExportXmlDelegate(IntPtr self, byte* id, IntPtr path, int format, out int errors, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ExportObjectXmlDelegate(IntPtr self, byte* id, IntPtr path, int format, IntPtr name, int objType, out int errors, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ImportXmlDelegate(IntPtr self, byte* id, IntPtr path, int flags, int mode, IntPtr reserved, out int errors, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int BuildDelegate(IntPtr self, byte* id, out uint errors, out uint warnings, out uint checkWarnings, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int RebuildDelegate(IntPtr self, byte* id, int labelAssignment, int checkProgram, out uint errors, out uint warnings, out uint checkWarnings, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetCommentDelegate(IntPtr self, byte* id, IntPtr name, IntPtr context, int objType, int props, ref IntPtr text, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int RenameObjectDelegate(IntPtr self, byte* id, IntPtr name, int objType, IntPtr newName, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int DeleteObjectDelegate(IntPtr self, byte* id, IntPtr name, int objType, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ChangePlcTypeDelegate(IntPtr self, byte* id, uint series, uint cpu, IntPtr user, IntPtr pwd, IntPtr newPath, int overwrite, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int SimpleVerifyDelegate(IntPtr self, byte* id, IntPtr path, IntPtr reportDir, IntPtr srcHeader, IntPtr dstHeader, out int identical, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int IsSimulationDelegate(IntPtr self, byte* id, out uint status, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int StartSimulatorDelegate(IntPtr self, byte* id, int startupMode, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int StopSimulatorDelegate(IntPtr self, byte* id, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ReadRandomDelegate(IntPtr self, byte* id, IntPtr* addresses, uint count, ushort* values, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int WriteOpenDelegate(IntPtr self, byte* id, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int WriteRunDelegate(IntPtr self, byte* id, uint bitLen, uint wordLen, uint dwordLen, uint qwordLen,
        char* bitDevices, char* wordDevices, char* dwordDevices, char* qwordDevices,
        ushort* bitValues, ushort* wordValues, uint* dwordValues, ulong* qwordValues, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int WriteCloseDelegate(IntPtr self, byte* id, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int IsOnlineDelegate(IntPtr self, byte* id, out int online, out int simulation, out IntPtr cpu, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetErrorMessageDelegate(IntPtr self, byte* id, uint errorCode, out IntPtr message, out int code);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int OnlineOpenDelegate(IntPtr self, byte* id, uint operation, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int LogonDelegate(IntPtr self, byte* id, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetPlcRunStatusDelegate(IntPtr self, byte* id, out ushort status, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetPlcModeDelegate(IntPtr self, byte* id, out int mode, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int SetPlcStatusModeDelegate(IntPtr self, byte* id, int status, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int SetPlcRunStatusDelegate(IntPtr self, byte* id, ushort target, ushort status, int netNo, int groupNo, int clearMode, int signalMode, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetFileListDelegate(IntPtr self, byte* id, out uint count, out IntPtr rows, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetPlcFileListDelegate(IntPtr self, byte* id, int driveNo, out uint count, out IntPtr rows, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int DownloadDelegate(IntPtr self, byte* id, int writeMode, uint count, PlcFileData* list, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int UploadDelegate(IntPtr self, byte* id, uint count, PlcFileData* list, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int UploadProjectDelegate(IntPtr self, byte* id, int driveNo, uint fileTypes, IntPtr password, out int dnavi, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int PlcFormatDataDelegate(IntPtr self, byte* id, uint count, PlcFileData* list, IntPtr folder, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int HardwareConfigDelegate(IntPtr self, byte* id, SystemConfigInfo* config, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int HardwareConfigFxvDelegate(IntPtr self, byte* id, SystemConfigInfoFxv* config, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ReadOpenDelegate(IntPtr self, byte* id, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ReadRunDelegate(IntPtr self, byte* id, int errorCheck, uint bitLen, uint wordLen, uint dwordLen, uint qwordLen,
        ushort* bitDevices, ushort* wordDevices, ushort* dwordDevices, ushort* qwordDevices,
        ushort* bitValues, ushort* wordValues, uint* dwordValues, ulong* qwordValues, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ReadCloseDelegate(IntPtr self, byte* id, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int MonitorAllDelegate(IntPtr self, byte* id, int action, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int MonitorPouDelegate(IntPtr self, byte* id, IntPtr pouName, IntPtr fbInstance, IntPtr location, int action, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ReadBufferMemoryDelegate(IntPtr self, byte* id, ushort ioNumber, int startOffset, int readSize, byte* data, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int SlmpExDelegate(IntPtr self, byte* id, ushort io, ushort network, ushort station, ushort slmpStation,
        ushort command, ushort subcommand, uint reqSize, byte* reqData, uint resSize,
        out uint recvSize, out IntPtr resData, out ushort pduRc, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int NoArgDelegate(IntPtr self, byte* id, out int code);

    // ---- pack-1 records (native GXW3Call reads these without alignment padding) ----
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private unsafe struct PlcFileData
    {
        public ushort FileType;
        public fixed ushort FileName[257];
        public int DriveNo;
        public fixed byte FilePassword[33];
        public ulong FileSize;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private unsafe struct PlcFile
    {
        public ushort FileType;
        public fixed ushort FileName[257];
        public ushort LastTime;
        public ushort LastDay;
        public ulong FileSize;
        public fixed ushort TitleData[129];
    }

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private unsafe struct SystemBaseDetail { public ushort SlotNum; public ushort Series; public ushort UnitCode; }
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private unsafe struct SystemPowerInfo { public ushort Series; public ushort UnitCode; }
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private unsafe struct SystemSlotInfo { public ushort Series; public ushort IONum; public ushort UnitKind; public ushort UnitDetailKind; public ushort XY; public ushort UnitCode; public ushort ExUnitCode; }
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private unsafe struct SystemBaseInfo
    {
        public SystemBaseDetail Detail;
        public SystemPowerInfo Power1;
        public SystemPowerInfo Power2;
        public fixed ushort Slots[13 * 7];
    }
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private unsafe struct SystemConfigInfo
    {
        public fixed ushort Bases[8 * (3 + 2 + 2 + 13 * 7)];
    }
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private unsafe struct SystemSlotInfoFxv
    {
        public byte Series, INum, ONum, UnitKind, X, Y;
        public ushort UnitCode, ExUnitCode;
    }
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private unsafe struct SystemConfigInfoFxv
    {
        public fixed ushort Slots[128 * 5];
    }

    private sealed class Bstr : IDisposable
    {
        public readonly IntPtr Ptr;
        public Bstr(string value) { Ptr = Marshal.StringToBSTR(value ?? ""); }
        public void Dispose() { if (Ptr != IntPtr.Zero) Marshal.FreeBSTR(Ptr); }
    }

    private Core() { }

    public Core(string dllOverride)
    {
        json = new JavaScriptSerializer();
        dllPath = FindDll(dllOverride);
        CT.ITypeLib lib;
        int hr = LoadTypeLibEx(dllPath, 2, out lib);
        if (hr < 0) Marshal.ThrowExceptionForHR(hr);
        try
        {
            offsets["Product"] = ReadOffsets(lib, ProductIid);
            offsets["Project"] = ReadOffsets(lib, ProjectIid);
            offsets["Session"] = ReadOffsets(lib, SessionIid);
            offsets["View"] = ReadOffsets(lib, ViewIid);
            offsets["Communication"] = ReadOffsets(lib, CommIid);
        }
        finally { Marshal.ReleaseComObject(lib); }
    }

    private static string FindDll(string explicitPath)
    {
        if (!string.IsNullOrEmpty(explicitPath))
        {
            if (!File.Exists(explicitPath)) throw new FileNotFoundException("GXW3Call.dll not found: " + explicitPath);
            return explicitPath;
        }
        string env = Environment.GetEnvironmentVariable("GXW3CALL_DLL");
        if (!string.IsNullOrEmpty(env) && File.Exists(env)) return env;
        using (RegistryKey baseKey = RegistryKey.OpenBaseKey(RegistryHive.ClassesRoot, RegistryView.Registry32))
        using (RegistryKey key = baseKey.OpenSubKey("CLSID\\{" + ProductClsid + "}\\InprocServer32"))
        {
            if (key != null)
            {
                string value = key.GetValue(null) as string;
                if (!string.IsNullOrEmpty(value) && File.Exists(value.Trim().Trim('"'))) return value.Trim().Trim('"');
            }
        }
        throw new FileNotFoundException("GXW3Call.dll is not registered in the 32-bit COM registry.");
    }

    private static Dictionary<string, int> ReadOffsets(CT.ITypeLib lib, string iidText)
    {
        Guid iid = new Guid(iidText);
        CT.ITypeInfo info;
        lib.GetTypeInfoOfGuid(ref iid, out info);
        CT.ITypeInfo iface = info;
        bool extra = false;
        try
        {
            CT.TYPEATTR attr = TypeAttr(info);
            if (attr.typekind == CT.TYPEKIND.TKIND_DISPATCH)
            {
                int refType;
                info.GetRefTypeOfImplType(-1, out refType);
                info.GetRefTypeInfo(refType, out iface);
                extra = true;
            }
            CT.TYPEATTR ia = TypeAttr(iface);
            Dictionary<string, int> map = new Dictionary<string, int>(StringComparer.Ordinal);
            for (int i = 0; i < ia.cFuncs; i++)
            {
                IntPtr p;
                iface.GetFuncDesc(i, out p);
                try
                {
                    CT.FUNCDESC fd = (CT.FUNCDESC)Marshal.PtrToStructure(p, typeof(CT.FUNCDESC));
                    string name, doc, help;
                    int ctx;
                    iface.GetDocumentation(fd.memid, out name, out doc, out ctx, out help);
                    if (!string.IsNullOrEmpty(name)) map[name] = fd.oVft;
                }
                finally { iface.ReleaseFuncDesc(p); }
            }
            return map;
        }
        finally
        {
            if (extra && iface != null) Marshal.ReleaseComObject(iface);
            if (info != null) Marshal.ReleaseComObject(info);
        }
    }

    private static CT.TYPEATTR TypeAttr(CT.ITypeInfo type)
    {
        IntPtr p;
        type.GetTypeAttr(out p);
        try { return (CT.TYPEATTR)Marshal.PtrToStructure(p, typeof(CT.TYPEATTR)); }
        finally { type.ReleaseTypeAttr(p); }
    }

    private T Method<T>(IntPtr obj, string iface, string name) where T : class
    {
        int offset = offsets[iface][name];
        IntPtr vtbl = Marshal.ReadIntPtr(obj);
        IntPtr fn = Marshal.ReadIntPtr(vtbl, offset);
        return (T)(object)Marshal.GetDelegateForFunctionPointer(fn, typeof(T));
    }

    private IntPtr Activate(Guid clsid, Guid iid, string iface)
    {
        IntPtr p;
        int hr = CoCreateInstance(ref clsid, IntPtr.Zero, CLSCTX_INPROC_SERVER, ref iid, out p);
        if (hr < 0) Marshal.ThrowExceptionForHR(hr);
        try
        {
            InitExDelegate init = Method<InitExDelegate>(p, iface, "InitializeEX");
            IntPtr culture = Marshal.StringToBSTR("en-US");
            try
            {
                int h2 = init(p, IntPtr.Zero, culture);
                if (h2 < 0) Marshal.ThrowExceptionForHR(h2);
            }
            finally { Marshal.FreeBSTR(culture); }
            return p;
        }
        catch
        {
            Marshal.Release(p);
            throw;
        }
    }

    private IntPtr Product() { if (product == IntPtr.Zero) product = Activate(new Guid(ProductClsid), new Guid(ProductIid), "Product"); return product; }
    private IntPtr Project() { if (project == IntPtr.Zero) project = Activate(new Guid(ProjectClsid), new Guid(ProjectIid), "Project"); return project; }
    private IntPtr Session() { if (session == IntPtr.Zero) session = Activate(new Guid(SessionClsid), new Guid(SessionIid), "Session"); return session; }
    private IntPtr View() { if (view == IntPtr.Zero) view = Activate(new Guid(ViewClsid), new Guid(ViewIid), "View"); return view; }
    private IntPtr Communication() { if (communication == IntPtr.Zero) communication = Activate(new Guid(CommClsid), new Guid(CommIid), "Communication"); return communication; }

    // ---------------- JSON helpers ----------------

    private static Dictionary<string, object> Ok(int hr, int rc, object data)
    {
        Dictionary<string, object> d = new Dictionary<string, object>();
        d["ok"] = true; d["hr"] = hr; d["rc"] = rc; d["data"] = data;
        return d;
    }

    private static Dictionary<string, object> Err(string message)
    {
        Dictionary<string, object> d = new Dictionary<string, object>();
        d["ok"] = false; d["error"] = message;
        return d;
    }

    public static string ErrorJson(Exception e)
    {
        Dictionary<string, object> d = Err(e.GetType().Name + ": " + e.Message);
        return Jsoner.Serialize(d);
    }

    private string Reply(string op, Dictionary<string, object> req)
    {
        switch (op)
        {
            case "ping": return Json(Ok(0, 0, new Dictionary<string, object> { { "pid", System.Diagnostics.Process.GetCurrentProcess().Id } }));
            case "offsets": return Offsets();
            case "docs": return Docs(req);
            case "info": return Info();
            case "catalog": return Catalog();
            case "catalog_types": return CatalogTypes(req);
            case "catalog_languages": return CatalogLanguages(req);
            case "find_cpu": return FindCpu(req);
            case "create": return Create(req);
            case "open": return Open(req);
            case "attach": return Attach(req);
            case "close": return Close(req);
            case "save": return Save(req);
            case "save_as": return SaveAs(req);
            case "plc_type": return PlcType(req);
            case "flags": return Flags(req);
            case "pous": return Names(req, "GetPOUNames");
            case "global_labels": return Names(req, "GetGlobalLabelListNames");
            case "sdts": return Names(req, "GetSDTNames");
            case "export_xml": return ExportXml(req);
            case "export_object_xml": return ExportObjectXml(req);
            case "import_xml": return ImportXml(req);
            case "build": return Build(req);
            case "rebuild": return Rebuild(req);
            case "comments": return Comments(req);
            case "rename_object": return RenameObject(req);
            case "delete_object": return DeleteObject(req);
            case "change_plc_type": return ChangePlcType(req);
            case "verify": return Verify(req);
            case "error_message": return ErrorMessage(req);
            case "read_devices": return ReadDevices(req);
            case "write_devices": return WriteDevices(req);
            case "is_online": return IsOnline(req);
            case "sim_state": return SimState(req);
            case "sim_start": return SimStart(req);
            case "sim_stop": return SimStop(req);
            // Shared with the simulator path: Project.download() sends
            // sim_start -> online_open -> download, so these three stay callable.
            // A direct host caller can therefore still attempt a transfer; the
            // host has no notion of "this project is connected to a real PLC".
            // See README "Trust boundary" / docs/UNSUPPORTED.md section 1.
            case "online_open": return OnlineOpen(req);
            case "online_close":
#if GXW3HOST_ALLOW_REAL_PLC
                return OnlineClose(req);
#else
                return Json(Err("REAL_PLC_DISABLED: " + op + " is compiled out of this host build"));
#endif
            case "logon":
#if GXW3HOST_ALLOW_REAL_PLC
                return Logon(req);
#else
                return Json(Err("REAL_PLC_DISABLED: " + op + " is compiled out of this host build"));
#endif
            case "plc_run_status": return PlcRunStatus(req);
            case "plc_mode": return PlcMode(req);
            case "set_status_mode":
#if GXW3HOST_ALLOW_REAL_PLC
                return SetStatusMode(req);
#else
                return Json(Err("REAL_PLC_DISABLED: " + op + " is compiled out of this host build"));
#endif
            case "set_run_status":
#if GXW3HOST_ALLOW_REAL_PLC
                return SetRunStatus(req);
#else
                return Json(Err("REAL_PLC_DISABLED: " + op + " is compiled out of this host build"));
#endif
            case "download_files": return DownloadFiles(req);
            case "plc_file_list": return PlcFileList(req);
            case "download": return Download(req);
            case "upload": return Upload(req);
            case "upload_project":
#if GXW3HOST_ALLOW_REAL_PLC
                return UploadProject(req);
#else
                return Json(Err("REAL_PLC_DISABLED: " + op + " is compiled out of this host build"));
#endif
            case "export_plc_format": return PlcFormatData(req, true);
            case "import_plc_format": return PlcFormatData(req, false);
            case "hardware_config": return HardwareConfig(req);
            case "hardware_config_fxv": return HardwareConfigFxv(req);
            case "read_devices_run": return ReadDevicesRun(req);
            case "monitor_all": return MonitorAll(req);
            case "monitor_pou": return MonitorPou(req);
            case "read_buffer": return ReadBuffer(req);
            case "slmp":
#if GXW3HOST_ALLOW_REAL_PLC
                return Slmp(req);
#else
                return Json(Err("REAL_PLC_DISABLED: " + op + " is compiled out of this host build"));
#endif
            case "slmp_open":
#if GXW3HOST_ALLOW_REAL_PLC
                return SlmpOpen(req, true);
#else
                return Json(Err("REAL_PLC_DISABLED: " + op + " is compiled out of this host build"));
#endif
            case "slmp_close":
#if GXW3HOST_ALLOW_REAL_PLC
                return SlmpOpen(req, false);
#else
                return Json(Err("REAL_PLC_DISABLED: " + op + " is compiled out of this host build"));
#endif
            case "shutdown": return Shutdown();
            default: return Json(Err("unknown op: " + op));
        }
    }

    internal string Hello(string helloLine, string token, out bool authed)
    {
        // The listening host requires {"op":"hello","token":"..."} as its first
        // line.  This keeps stray local clients from driving the COM bridge; it
        // is an accident guard, not a security boundary (same-user code can read
        // the launch arguments or rebuild the host).
        authed = false;
        if (helloLine != null)
        {
            try
            {
                Dictionary<string, object> hreq = json.Deserialize<Dictionary<string, object>>(helloLine);
                string hop = Convert.ToString(hreq.ContainsKey("op") ? hreq["op"] : "");
                string htok = Convert.ToString(hreq.ContainsKey("token") ? hreq["token"] : "");
                authed = hop == "hello" && token != null && htok != null &&
                    string.Equals(htok, token, StringComparison.Ordinal);
            }
            catch (Exception) { authed = false; }
        }
        if (!authed)
            return Json(Err("host authentication required (send hello with the launch token)"));
        return Json(Ok(0, 0, new Dictionary<string, object> { { "hello", true } }));
    }

    internal string Handle(string line)
    {
        Dictionary<string, object> req = json.Deserialize<Dictionary<string, object>>(line);
        string op = Convert.ToString(req.ContainsKey("op") ? req["op"] : "");
        return Reply(op, req);
    }

    private string Json(object value) { return json.Serialize(value); }

    private static string Str(Dictionary<string, object> o, string key, string def = null)
    {
        if (!o.ContainsKey(key) || o[key] == null) return def;
        return Convert.ToString(o[key]);
    }
    private static int IntOf(Dictionary<string, object> o, string key, int def = 0)
    {
        if (!o.ContainsKey(key) || o[key] == null) return def;
        object v = o[key];
        if (v is int) return (int)v;
        if (v is long) return (int)(long)v;
        if (v is uint) return (int)(uint)v;
        if (v is decimal) return (int)(decimal)v;
        if (v is double) return (int)(double)v;
        return Convert.ToInt32(v);
    }
    private static bool BoolOf(Dictionary<string, object> o, string key, bool def = false)
    {
        if (!o.ContainsKey(key) || o[key] == null) return def;
        object v = o[key];
        if (v is bool) return (bool)v;
        return Convert.ToBoolean(v);
    }
    private static string HexId(byte[] id)
    {
        StringBuilder sb = new StringBuilder(64);
        for (int i = 0; i < 32; i++) sb.Append(id[i].ToString("x2"));
        return sb.ToString();
    }
    private static byte[] Unhex(string hex)
    {
        byte[] b = new byte[32];
        if (string.IsNullOrEmpty(hex) || hex.Length < 64) return b;
        for (int i = 0; i < 32; i++) b[i] = Convert.ToByte(hex.Substring(i * 2, 2), 16);
        return b;
    }
    private static string ReadFixed(char* start, int capacity)
    {
        int n = 0;
        while (n < capacity && start[n] != '\0') n++;
        return new string(start, 0, n);
    }
    private static string ReadBstr(IntPtr p)
    {
        if (p == IntPtr.Zero) return null;
        try { return Marshal.PtrToStringBSTR(p); }
        finally { Marshal.FreeBSTR(p); }
    }

    // ---------------- Product catalog ----------------

    private sealed class SeriesInfo { public uint Id; public string Name; public List<KeyValuePair<uint, string>> Types; }

    private static void ReadProductRows(IntPtr rows, uint count, List<KeyValuePair<uint, string>> into)
    {
        byte* b = (byte*)rows;
        for (int i = 0; i < count; i++)
        {
            uint id = *(uint*)(b + i * 48);
            char* name = (char*)(b + i * 48 + 4);
            into.Add(new KeyValuePair<uint, string>(id, ReadFixed(name, 22)));
        }
    }

    private string Docs(Dictionary<string, object> req)
    {
        string ifaceName = Str(req, "interface", "Communication");
        string iidText;
        if (ifaceName == "Project") iidText = ProjectIid;
        else if (ifaceName == "Session") iidText = SessionIid;
        else if (ifaceName == "View") iidText = ViewIid;
        else if (ifaceName == "Product") iidText = ProductIid;
        else iidText = CommIid;
        CT.ITypeLib lib;
        int hr = LoadTypeLibEx(dllPath, 2, out lib);
        if (hr < 0) Marshal.ThrowExceptionForHR(hr);
        List<object> rows = new List<object>();
        try
        {
            Guid iid = new Guid(iidText);
            CT.ITypeInfo info;
            lib.GetTypeInfoOfGuid(ref iid, out info);
            CT.ITypeInfo iface = info;
            bool extra = false;
            try
            {
                CT.TYPEATTR attr = TypeAttr(info);
                if (attr.typekind == CT.TYPEKIND.TKIND_DISPATCH)
                {
                    int refType;
                    info.GetRefTypeOfImplType(-1, out refType);
                    info.GetRefTypeInfo(refType, out iface);
                    extra = true;
                }
                CT.TYPEATTR ia = TypeAttr(iface);
                for (int i = 0; i < ia.cFuncs; i++)
                {
                    IntPtr p;
                    iface.GetFuncDesc(i, out p);
                    try
                    {
                        CT.FUNCDESC fd = (CT.FUNCDESC)Marshal.PtrToStructure(p, typeof(CT.FUNCDESC));
                        string name, doc, help;
                        int ctx;
                        iface.GetDocumentation(fd.memid, out name, out doc, out ctx, out help);
                        if (string.IsNullOrEmpty(name)) continue;
                        Dictionary<string, object> row = new Dictionary<string, object>();
                        row["name"] = name; row["doc"] = doc; row["help"] = help; row["ctx"] = ctx;
                        rows.Add(row);
                    }
                    finally { iface.ReleaseFuncDesc(p); }
                }
            }
            finally
            {
                if (extra && iface != null) Marshal.ReleaseComObject(iface);
                if (info != null) Marshal.ReleaseComObject(info);
            }
        }
        finally { Marshal.ReleaseComObject(lib); }
        return Json(Ok(0, 0, new Dictionary<string, object> { { "interface", ifaceName }, { "docs", rows } }));
    }

    private string Offsets()
    {
        Dictionary<string, object> all = new Dictionary<string, object>();
        foreach (KeyValuePair<string, Dictionary<string, int>> iface in offsets)
        {
            Dictionary<string, object> m = new Dictionary<string, object>();
            List<string> keys = new List<string>(iface.Value.Keys);
            keys.Sort(StringComparer.Ordinal);
            foreach (string k in keys) m[k] = iface.Value[k];
            all[iface.Key] = m;
        }
        return Json(Ok(0, 0, all));
    }

    private string Info()
    {
        int version = 0;
        int hr = Method<GetVersionDelegate>(Product(), "Product", "GetOpenIFVersion")(Product(), out version);
        Dictionary<string, object> data = new Dictionary<string, object>();
        data["openif_version"] = version;
        data["dll"] = dllPath;
        data["bits"] = IntPtr.Size * 8;
        return Json(Ok(hr, 0, data));
    }

    private List<SeriesInfo> EnsureCatalog()
    {
        if (catalog != null) return catalog;
        catalog = new List<SeriesInfo>();
        byte[] zeroBuf = new byte[65536];
        uint count;
        IntPtr rows;
        int code;
        int hr;
        fixed (byte* zero = zeroBuf)
        {
            hr = Method<ListCatalogDelegate>(Product(), "Product", "GetPlcSeriesList")(Product(), zero, 30, out count, out rows, out code);
            if (hr < 0 || code != 0)
            {
                catalogHr = hr; catalogCode = code;
                catalog = null;
                return new List<SeriesInfo>();
            }
            List<KeyValuePair<uint, string>> series;
            try
            {
                series = new List<KeyValuePair<uint, string>>();
                if (count > 4096) throw new InvalidOperationException("series list too large");
                if (count > 0 && rows != IntPtr.Zero) ReadProductRows(rows, count, series);
            }
            finally { if (rows != IntPtr.Zero) Marshal.FreeCoTaskMem(rows); }
            foreach (KeyValuePair<uint, string> s in series)
            {
                uint tcount; IntPtr trows; int tcode;
                int thr = Method<ListKeyedDelegate>(Product(), "Product", "GetPlcTypeList")(Product(), zero, s.Key, 30, out tcount, out trows, out tcode);
                List<KeyValuePair<uint, string>> types = new List<KeyValuePair<uint, string>>();
                try
                {
                    if (thr >= 0 && tcode == 0 && tcount > 0 && trows != IntPtr.Zero && tcount <= 4096) ReadProductRows(trows, tcount, types);
                }
                finally { if (trows != IntPtr.Zero) Marshal.FreeCoTaskMem(trows); }
                SeriesInfo info = new SeriesInfo();
                info.Id = s.Key; info.Name = s.Value; info.Types = types;
                catalog.Add(info);
            }
        }
        return catalog;
    }

    private int catalogHr, catalogCode;

    private string Catalog()
    {
        catalogHr = 0; catalogCode = 0;
        List<SeriesInfo> list = EnsureCatalog();
        List<object> outList = new List<object>();
        foreach (SeriesInfo s in list)
        {
            List<object> types = new List<object>();
            foreach (KeyValuePair<uint, string> t in s.Types)
                types.Add(new Dictionary<string, object> { { "id", t.Key }, { "name", t.Value } });
            outList.Add(new Dictionary<string, object> { { "id", s.Id }, { "name", s.Name }, { "types", types } });
        }
        return Json(Ok(catalogHr, catalogCode, outList));
    }

    private string CatalogTypes(Dictionary<string, object> req)
    {
        uint series = (uint)IntOf(req, "series", 0);
        byte[] zeroBuf = new byte[65536];
        uint count; IntPtr rows; int code;
        int hr;
        fixed (byte* zero = zeroBuf)
        {
            hr = Method<ListKeyedDelegate>(Product(), "Product", "GetPlcTypeList")(Product(), zero, series, 30, out count, out rows, out code);
        }
        List<object> list = new List<object>();
        try
        {
            List<KeyValuePair<uint, string>> items = new List<KeyValuePair<uint, string>>();
            if (hr >= 0 && code == 0 && count > 0 && rows != IntPtr.Zero && count <= 4096) ReadProductRows(rows, count, items);
            foreach (KeyValuePair<uint, string> t in items)
                list.Add(new Dictionary<string, object> { { "id", t.Key }, { "name", t.Value } });
        }
        finally { if (rows != IntPtr.Zero) Marshal.FreeCoTaskMem(rows); }
        return Json(Ok(hr, code, list));
    }

    private string CatalogLanguages(Dictionary<string, object> req)
    {
        uint cpu = (uint)IntOf(req, "cpu", 0);
        byte[] zeroBuf = new byte[65536];
        uint count; IntPtr rows; int code;
        int hr;
        fixed (byte* zero = zeroBuf)
        {
            hr = Method<ListKeyedDelegate>(Product(), "Product", "GetLanguageTypeList")(Product(), zero, cpu, 30, out count, out rows, out code);
        }
        List<object> list = new List<object>();
        try
        {
            List<KeyValuePair<uint, string>> items = new List<KeyValuePair<uint, string>>();
            if (hr >= 0 && code == 0 && count > 0 && rows != IntPtr.Zero && count <= 4096) ReadProductRows(rows, count, items);
            foreach (KeyValuePair<uint, string> t in items)
                list.Add(new Dictionary<string, object> { { "id", t.Key }, { "name", t.Value } });
        }
        finally { if (rows != IntPtr.Zero) Marshal.FreeCoTaskMem(rows); }
        return Json(Ok(hr, code, list));
    }

    private string FindCpu(Dictionary<string, object> req)
    {
        string name = Str(req, "name");
        if (string.IsNullOrEmpty(name)) return Json(Err("name is required"));
        string wanted = name.Trim();
        List<SeriesInfo> list = EnsureCatalog();
        foreach (SeriesInfo s in list)
            foreach (KeyValuePair<uint, string> t in s.Types)
                if (string.Equals(t.Value, wanted, StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(t.Value + "CPU", wanted, StringComparison.OrdinalIgnoreCase))
                {
                    Dictionary<string, object> d = new Dictionary<string, object>();
                    d["series"] = s.Id; d["series_name"] = s.Name; d["cpu"] = t.Key; d["name"] = t.Value;
                    return Json(Ok(0, 0, d));
                }
        return Json(Err("CPU not found in catalog: " + wanted));
    }

    // ---------------- Project lifecycle ----------------

    private string Create(Dictionary<string, object> req)
    {
        string path = Str(req, "path");
        if (string.IsNullOrEmpty(path)) return Json(Err("path is required"));
        int series = IntOf(req, "series", -1), cpu = IntOf(req, "cpu", -1);
        string cpuName = Str(req, "cpu_name");
        if (cpuName != null)
        {
            string wanted = cpuName.Trim();
            foreach (SeriesInfo s in EnsureCatalog())
                foreach (KeyValuePair<uint, string> t in s.Types)
                    if (string.Equals(t.Value, wanted, StringComparison.OrdinalIgnoreCase) ||
                        string.Equals(t.Value + "CPU", wanted, StringComparison.OrdinalIgnoreCase))
                    { series = (int)s.Id; cpu = (int)t.Key; }
        }
        if (series < 0 || cpu < 0) return Json(Err("series/cpu or cpu_name is required"));
        int language = IntOf(req, "language", 1);
        int timeout = IntOf(req, "timeout", 60);
        int ui = IntOf(req, "ui", 2);
        string title = Str(req, "title", Path.GetFileNameWithoutExtension(path));
        byte[] id = new byte[65536];
        int code;
        int hr;
        using (Bstr p = new Bstr(path))
        using (Bstr t = new Bstr(title))
        {
            fixed (byte* idp = id)
            {
                hr = Method<CreateProjectDelegate>(Project(), "Project", "CreateNewProject")(
                    Project(), p.Ptr, t.Ptr, 0, (uint)series, (uint)cpu, (uint)language, (ushort)timeout, ui, idp, out code);
            }
        }
        string hex = HexId(id);
        if (hr >= 0 && code == 0) openIds.Add(hex);
        Dictionary<string, object> data = new Dictionary<string, object> { { "id", hex } };
        return Json(Ok(hr, code, data));
    }

    private string Open(Dictionary<string, object> req)
    {
        string path = Str(req, "path");
        if (string.IsNullOrEmpty(path)) return Json(Err("path is required"));
        int timeout = IntOf(req, "timeout", 60);
        int ui = IntOf(req, "ui", 2);
        bool readOnly = BoolOf(req, "readonly", false);
        byte[] id = new byte[65536];
        int code, hr;
        int ro = readOnly ? 1 : 0;
        using (Bstr p = new Bstr(path))
        {
            fixed (byte* idp = id)
            {
                hr = Method<OpenProjectDelegate>(Project(), "Project", "OpenProject")(
                    Project(), p.Ptr, (ushort)timeout, ui, idp, ref ro, out code);
            }
        }
        string hex = HexId(id);
        if (hr >= 0 && code == 0) openIds.Add(hex);
        Dictionary<string, object> data = new Dictionary<string, object> { { "id", hex }, { "readonly", ro != 0 } };
        return Json(Ok(hr, code, data));
    }

    private string Attach(Dictionary<string, object> req)
    {
        string path = Str(req, "path");
        if (string.IsNullOrEmpty(path)) return Json(Err("path is required"));
        byte[] id = new byte[65536];
        int code, hr, ro = 0;
        using (Bstr p = new Bstr(path))
        {
            fixed (byte* idp = id)
            {
                hr = Method<AttachProjectDelegate>(Project(), "Project", "AttachProject")(
                    Project(), p.Ptr, idp, out ro, out code);
            }
        }
        string hex = HexId(id);
        if (hr >= 0 && code == 0) { openIds.Add(hex); attachedIds.Add(hex); }
        Dictionary<string, object> data = new Dictionary<string, object> { { "id", hex }, { "readonly", ro != 0 } };
        return Json(Ok(hr, code, data));
    }

    private string Close(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        string hex = HexId(id);
        bool attached = attachedIds.Contains(hex);
        int code = 0, hr = 0;
        if (!attached)
        {
            fixed (byte* idp = id)
            {
                hr = Method<CloseProjectDelegate>(Project(), "Project", "CloseProject")(Project(), idp, 0, out code);
            }
        }
        openIds.Remove(hex);
        attachedIds.Remove(hex);
        return Json(Ok(hr, code, new Dictionary<string, object> { { "attached", attached }, { "detached", attached } }));
    }

    private string Save(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int code;
        int hr;
        fixed (byte* idp = id)
        {
            hr = Method<SaveProjectDelegate>(Project(), "Project", "SaveProject")(Project(), idp, out code);
        }
        return Json(Ok(hr, code, new Dictionary<string, object>()));
    }

    private string SaveAs(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        string path = Str(req, "path");
        string title = Str(req, "title", Path.GetFileNameWithoutExtension(path ?? ""));
        int saveType = IntOf(req, "save_type", 0);
        int inherit = IntOf(req, "inherit", 0);
        int code, hr;
        using (Bstr p = new Bstr(path))
        using (Bstr t = new Bstr(title))
        {
            fixed (byte* idp = id)
            {
                hr = Method<SaveAsProjectDelegate>(Project(), "Project", "SaveAsProject")(
                    Project(), idp, p.Ptr, t.Ptr, saveType, inherit, out code);
            }
        }
        return Json(Ok(hr, code, new Dictionary<string, object>()));
    }

    private string PlcType(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int code, hr;
        IntPtr text = IntPtr.Zero;
        string name;
        fixed (byte* idp = id)
        {
            hr = Method<GetTextDelegate>(Project(), "Project", "GetPlcTypeString")(Project(), idp, out text, out code);
        }
        name = ReadBstr(text);
        Dictionary<string, object> data = new Dictionary<string, object> { { "name", name } };
        uint plcType = 0, series = 0;
        int code2 = 0, hr2 = 0;
        fixed (byte* idp = id)
        {
            hr2 = Method<GetPlcTypeDelegate>(Project(), "Project", "GetPlcType")(Project(), idp, out plcType, out series, out code2);
        }
        if (hr2 >= 0 && code2 == 0) { data["series"] = series; data["type"] = plcType; }
        return Json(Ok(hr, code, data));
    }

    private string Flags(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int compiled = 0, modified = 0, code = 0, hr = 0;
        fixed (byte* idp = id)
        {
            hr = Method<GetFlagDelegate>(Project(), "Project", "IsProjectCompiled")(Project(), idp, out compiled, out code);
            if (hr >= 0 && code == 0)
            {
                int c2;
                int h2 = Method<GetFlagDelegate>(Project(), "Project", "IsProjectModified")(Project(), idp, out modified, out c2);
                if (h2 < 0 || c2 != 0) { hr = h2; code = c2; }
            }
        }
        Dictionary<string, object> data = new Dictionary<string, object> { { "compiled", compiled != 0 }, { "modified", modified != 0 } };
        return Json(Ok(hr, code, data));
    }

    private string Names(Dictionary<string, object> req, string method)
    {
        byte[] id = Unhex(Str(req, "id"));
        int code, hr;
        uint count; IntPtr rows;
        fixed (byte* idp = id)
        {
            if (method == "GetPOUNames")
            {
                int filter = IntOf(req, "pou_type", 0);
                hr = Method<GetNamesDelegate>(Project(), "Project", method)(Project(), idp, filter, out count, out rows, out code);
            }
            else
            {
                hr = Method<GetNamesSimpleDelegate>(Project(), "Project", method)(Project(), idp, out count, out rows, out code);
            }
        }
        List<object> list = new List<object>();
        try
        {
            if (hr >= 0 && code == 0 && count > 0 && rows != IntPtr.Zero && count <= 32768)
            {
                byte* b = (byte*)rows;
                for (int i = 0; i < count; i++)
                {
                    char* nm = (char*)(b + i * 514);
                    list.Add(ReadFixed(nm, 257));
                }
            }
        }
        finally { if (rows != IntPtr.Zero) Marshal.FreeCoTaskMem(rows); }
        return Json(Ok(hr, code, list));
    }

    private string ExportXml(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        string path = Str(req, "path");
        int format = IntOf(req, "format", 1);
        int errors, code, hr;
        using (Bstr p = new Bstr(path))
        {
            fixed (byte* idp = id)
            {
                hr = Method<ExportXmlDelegate>(Project(), "Project", "ExportProjectXml")(
                    Project(), idp, p.Ptr, format, out errors, out code);
            }
        }
        Dictionary<string, object> data = new Dictionary<string, object> { { "errors", errors } };
        return Json(Ok(hr, code, data));
    }

    private string ExportObjectXml(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        string path = Str(req, "path");
        string name = Str(req, "name", "");
        int format = IntOf(req, "format", 1);
        int objType = IntOf(req, "object_type", 0);
        int errors, code, hr;
        using (Bstr p = new Bstr(path))
        using (Bstr n = new Bstr(name))
        {
            fixed (byte* idp = id)
            {
                hr = Method<ExportObjectXmlDelegate>(Project(), "Project", "ExportObjectXml")(
                    Project(), idp, p.Ptr, format, n.Ptr, objType, out errors, out code);
            }
        }
        Dictionary<string, object> data = new Dictionary<string, object> { { "errors", errors } };
        return Json(Ok(hr, code, data));
    }

    private string ImportXml(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        string path = Str(req, "path");
        int flags = IntOf(req, "flags", 0);
        int mode = IntOf(req, "mode", 1);
        string reserved = Str(req, "reserved", "");
        int errors, code, hr;
        using (Bstr p = new Bstr(path))
        using (Bstr r = new Bstr(reserved))
        {
            fixed (byte* idp = id)
            {
                hr = Method<ImportXmlDelegate>(Project(), "Project", "ImportProjectXml")(
                    Project(), idp, p.Ptr, flags, mode, r.Ptr, out errors, out code);
            }
        }
        Dictionary<string, object> data = new Dictionary<string, object> { { "errors", errors } };
        return Json(Ok(hr, code, data));
    }

    private string Build(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        uint errors, warnings, checkWarnings;
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<BuildDelegate>(Project(), "Project", "BuildProject")(
                Project(), idp, out errors, out warnings, out checkWarnings, out code);
        }
        Dictionary<string, object> data = new Dictionary<string, object>();
        data["errors"] = errors; data["warnings"] = warnings; data["check_warnings"] = checkWarnings;
        return Json(Ok(hr, code, data));
    }

    private string Rebuild(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int assignment = IntOf(req, "label_assignment", 2);
        int checkProgram = IntOf(req, "check_program", 1);
        uint errors, warnings, checkWarnings;
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<RebuildDelegate>(Project(), "Project", "RebuildProject")(
                Project(), idp, assignment, checkProgram, out errors, out warnings, out checkWarnings, out code);
        }
        Dictionary<string, object> data = new Dictionary<string, object>();
        data["errors"] = errors; data["warnings"] = warnings; data["check_warnings"] = checkWarnings;
        return Json(Ok(hr, code, data));
    }

    private string Comments(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        string context = Str(req, "context", "");
        int objType = IntOf(req, "object_type", 0x800);
        int props = IntOf(req, "properties", -1);
        IList devices = req.ContainsKey("devices") ? req["devices"] as IList : null;
        List<object> result = new List<object>();
        if (devices == null) return Json(Err("devices is required"));
        int lastHr = 0, lastCode = 0;
        using (Bstr ctx = new Bstr(context))
        {
            foreach (object dobj in devices)
            {
                string device = Convert.ToString(dobj);
                using (Bstr d = new Bstr(device))
                {
                    fixed (byte* idp = id)
                    {
                        IntPtr text = IntPtr.Zero;
                        int code;
                        int hr = Method<GetCommentDelegate>(Project(), "Project", "GetLabelDeviceComment")(
                            Project(), idp, d.Ptr, ctx.Ptr, objType, props, ref text, out code);
                        lastHr = hr; lastCode = code;
                        string comment = ReadBstr(text);
                        result.Add(new Dictionary<string, object> { { "device", device }, { "comment", comment } });
                    }
                }
            }
        }
        return Json(Ok(lastHr, lastCode, new Dictionary<string, object> { { "comments", result } }));
    }

    private string RenameObject(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        string name = Str(req, "name");
        string newName = Str(req, "new_name");
        int objType = IntOf(req, "object_type", 1);
        int code, hr;
        using (Bstr n = new Bstr(name))
        using (Bstr nn = new Bstr(newName))
        {
            fixed (byte* idp = id)
            {
                hr = Method<RenameObjectDelegate>(Project(), "Project", "RenameObject")(
                    Project(), idp, n.Ptr, objType, nn.Ptr, out code);
            }
        }
        return Json(Ok(hr, code, new Dictionary<string, object>()));
    }

    private string DeleteObject(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        string name = Str(req, "name");
        int objType = IntOf(req, "object_type", 1);
        int code, hr;
        using (Bstr n = new Bstr(name))
        {
            fixed (byte* idp = id)
            {
                hr = Method<DeleteObjectDelegate>(Project(), "Project", "DeleteProjectViewObject")(
                    Project(), idp, n.Ptr, objType, out code);
            }
        }
        return Json(Ok(hr, code, new Dictionary<string, object>()));
    }

    private string ChangePlcType(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        uint series = (uint)IntOf(req, "series", 0), cpu = (uint)IntOf(req, "cpu", 0);
        string cpuName = Str(req, "cpu_name");
        if (cpuName != null)
        {
            string wanted = cpuName.Trim();
            foreach (SeriesInfo s in EnsureCatalog())
                foreach (KeyValuePair<uint, string> t in s.Types)
                    if (string.Equals(t.Value, wanted, StringComparison.OrdinalIgnoreCase) ||
                        string.Equals(t.Value + "CPU", wanted, StringComparison.OrdinalIgnoreCase))
                    { series = s.Id; cpu = t.Key; }
        }
        string user = Str(req, "user", ""), pwd = Str(req, "password", ""), newPath = Str(req, "new_path", "");
        int overwrite = IntOf(req, "overwrite", 0);
        int code, hr;
        using (Bstr u = new Bstr(user))
        using (Bstr p = new Bstr(pwd))
        using (Bstr np = new Bstr(newPath))
        {
            fixed (byte* idp = id)
            {
                hr = Method<ChangePlcTypeDelegate>(Project(), "Project", "ChangePlcType")(
                    Project(), idp, series, cpu, u.Ptr, p.Ptr, np.Ptr, overwrite, out code);
            }
        }
        return Json(Ok(hr, code, new Dictionary<string, object>()));
    }

    private string Verify(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        string other = Str(req, "other_path");
        string reportDir = Str(req, "report_dir", "");
        string srcHeader = Str(req, "source_header", "");
        string dstHeader = Str(req, "destination_header", "");
        int identical = 0, code, hr;
        using (Bstr o = new Bstr(other))
        using (Bstr r = new Bstr(reportDir))
        using (Bstr s = new Bstr(srcHeader))
        using (Bstr d = new Bstr(dstHeader))
        {
            fixed (byte* idp = id)
            {
                hr = Method<SimpleVerifyDelegate>(Project(), "Project", "SimpleVerifyProject")(
                    Project(), idp, o.Ptr, r.Ptr, s.Ptr, d.Ptr, out identical, out code);
            }
        }
        return Json(Ok(hr, code, new Dictionary<string, object> { { "identical", identical != 0 } }));
    }

    private string ErrorMessage(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        uint errCode = (uint)IntOf(req, "code", 0);
        int code, hr;
        IntPtr msg = IntPtr.Zero;
        fixed (byte* idp = id)
        {
            hr = Method<GetErrorMessageDelegate>(Communication(), "Communication", "GetErrorMessage")(
                Communication(), idp, errCode, out msg, out code);
        }
        string text = ReadBstr(msg);
        return Json(Ok(hr, code, new Dictionary<string, object> { { "message", text } }));
    }

    // ---------------- Simulator / devices ----------------

    private string SimState(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        uint status = 0;
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<IsSimulationDelegate>(Session(), "Session", "IsSimulation")(Session(), idp, out status, out code);
        }
        return Json(Ok(hr, code, new Dictionary<string, object> { { "status", status } }));
    }

    private string SimStart(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int startup = IntOf(req, "startup_mode", 0);
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<StartSimulatorDelegate>(View(), "View", "StartSimulator")(View(), idp, startup, out code);
        }
        Dictionary<string, object> data = new Dictionary<string, object>();
        uint status = 0; int c2 = 0, h2;
        fixed (byte* idp = id)
        {
            h2 = Method<IsSimulationDelegate>(Session(), "Session", "IsSimulation")(Session(), idp, out status, out c2);
        }
        data["session_status"] = status;
        data["session_checked"] = h2 >= 0 && c2 == 0;
        return Json(Ok(hr, code, data));
    }

    private string SimStop(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<StopSimulatorDelegate>(View(), "View", "StopSimulator")(View(), idp, out code);
        }
        return Json(Ok(hr, code, new Dictionary<string, object>()));
    }

    private string IsOnline(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int online = 0, simulation = 0, code, hr;
        IntPtr cpu = IntPtr.Zero;
        fixed (byte* idp = id)
        {
            hr = Method<IsOnlineDelegate>(Communication(), "Communication", "IsPlcOnline")(
                Communication(), idp, out online, out simulation, out cpu, out code);
        }
        string cpuName = ReadBstr(cpu);
        Dictionary<string, object> data = new Dictionary<string, object>();
        data["online"] = online != 0; data["simulation"] = simulation != 0; data["plc_type"] = cpuName;
        uint status = 0; int c2 = 0;
        fixed (byte* idp = id)
        {
            int h2 = Method<IsSimulationDelegate>(Session(), "Session", "IsSimulation")(Session(), idp, out status, out c2);
            if (h2 >= 0 && c2 == 0) data["session_status"] = status;
        }
        return Json(Ok(hr, code, data));
    }

    private string ReadDevices(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        IList raw = req.ContainsKey("devices") ? req["devices"] as IList : null;
        if (raw == null || raw.Count == 0) return Json(Err("devices is required"));
        int n = raw.Count;
        IntPtr[] addresses = new IntPtr[n];
        ushort[] values = new ushort[n];
        int code = 0, hr = 0;
        try
        {
            for (int i = 0; i < n; i++) addresses[i] = Marshal.StringToBSTR(Convert.ToString(raw[i]));
            fixed (byte* idp = id)
            fixed (IntPtr* ap = addresses)
            fixed (ushort* vp = values)
            {
                hr = Method<ReadRandomDelegate>(Communication(), "Communication", "ReadDeviceRandom")(
                    Communication(), idp, ap, (uint)n, vp, out code);
            }
        }
        finally
        {
            for (int i = 0; i < n; i++) if (addresses[i] != IntPtr.Zero) Marshal.FreeBSTR(addresses[i]);
        }
        List<object> list = new List<object>();
        for (int i = 0; i < n; i++) list.Add((int)values[i]);
        return Json(Ok(hr, code, new Dictionary<string, object> { { "values", list } }));
    }

    private string WriteDevices(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        List<string> bitDevs = new List<string>(), wordDevs = new List<string>(), dwordDevs = new List<string>(), qwordDevs = new List<string>();
        List<ushort> bitVals = new List<ushort>(), wordVals = new List<ushort>();
        List<uint> dwordVals = new List<uint>();
        List<ulong> qwordVals = new List<ulong>();
        CollectWrites(req.ContainsKey("bits") ? req["bits"] as Dictionary<string, object> : null, bitDevs, bitVals);
        CollectWrites(req.ContainsKey("words") ? req["words"] as Dictionary<string, object> : null, wordDevs, wordVals);
        CollectWrites32(req.ContainsKey("dwords") ? req["dwords"] as Dictionary<string, object> : null, dwordDevs, dwordVals);
        CollectWrites64(req.ContainsKey("qwords") ? req["qwords"] as Dictionary<string, object> : null, qwordDevs, qwordVals);
        if (bitDevs.Count + wordDevs.Count + dwordDevs.Count + qwordDevs.Count == 0) return Json(Err("no devices to write"));
        int openCode = 0, runCode = 0, closeCode = 0, hrOpen = 0, hrRun = 0, hrClose = 0;
        string bits = string.Join("\0", bitDevs.ToArray()) + "\0";
        string words = string.Join("\0", wordDevs.ToArray()) + "\0";
        string dwords = string.Join("\0", dwordDevs.ToArray()) + "\0";
        string qwords = string.Join("\0", qwordDevs.ToArray()) + "\0";
        ushort[] bv = bitVals.ToArray(), wv = wordVals.ToArray();
        uint[] dv = dwordVals.ToArray();
        ulong[] qv = qwordVals.ToArray();
        fixed (byte* idp = id)
        {
            hrOpen = Method<WriteOpenDelegate>(Communication(), "Communication", "DeviceWriteOpen")(Communication(), idp, out openCode);
            if (hrOpen >= 0 && openCode == 0)
            {
                try
                {
                    fixed (char* bp = bits, wp = words, dp = dwords, qp = qwords)
                    fixed (ushort* bvp = bv, wvp = wv)
                    fixed (uint* dvp = dv)
                    fixed (ulong* qvp = qv)
                    {
                        hrRun = Method<WriteRunDelegate>(Communication(), "Communication", "DeviceWriteRun")(
                            Communication(), idp, (uint)bitDevs.Count, (uint)wordDevs.Count, (uint)dwordDevs.Count, (uint)qwordDevs.Count,
                            bp, wp, dp, qp, bvp, wvp, dvp, qvp, out runCode);
                    }
                }
                finally
                {
                    hrClose = Method<WriteCloseDelegate>(Communication(), "Communication", "DeviceWriteClose")(Communication(), idp, out closeCode);
                }
            }
        }
        Dictionary<string, object> data = new Dictionary<string, object>();
        data["open"] = openCode; data["run"] = runCode; data["close"] = closeCode;
        int hr = hrRun < 0 ? hrRun : (hrOpen < 0 ? hrOpen : hrClose);
        int rc = runCode != 0 ? runCode : (openCode != 0 ? openCode : closeCode);
        return Json(Ok(hr, rc, data));
    }

    private static void CollectWrites(Dictionary<string, object> src, List<string> devices, List<ushort> values)
    {
        if (src == null) return;
        foreach (KeyValuePair<string, object> kv in src)
        {
            devices.Add(kv.Key);
            values.Add((ushort)(Convert.ToInt32(kv.Value) & 0xFFFF));
        }
    }
    private static void CollectWrites32(Dictionary<string, object> src, List<string> devices, List<uint> values)
    {
        if (src == null) return;
        foreach (KeyValuePair<string, object> kv in src)
        {
            devices.Add(kv.Key);
            values.Add(unchecked((uint)Convert.ToInt64(kv.Value)));
        }
    }
    private static void CollectWrites64(Dictionary<string, object> src, List<string> devices, List<ulong> values)
    {
        if (src == null) return;
        foreach (KeyValuePair<string, object> kv in src)
        {
            devices.Add(kv.Key);
            values.Add(unchecked((ulong)Convert.ToInt64(kv.Value)));
        }
    }

    // ---------------- online / PLC transfer / hardware / monitoring ----------------

    private const int PlcFileDataStride = 561;   // pack 1: 2 + 257*2 + 4 + 33 + 8
    private const int PlcFileStride = 786;       // pack 1: 2 + 257*2 + 2 + 2 + 8 + 129*2

    private static string ReadFixedU16(ushort* start, int capacity)
    {
        int n = 0;
        while (n < capacity && start[n] != 0) n++;
        return new string((char*)start, 0, n);
    }
    private static string ReadFixedAscii(byte* start, int capacity)
    {
        int n = 0;
        while (n < capacity && start[n] != 0) n++;
        return Encoding.ASCII.GetString(start, n);
    }
    private static void WriteFixedU16(ushort* target, string value, int capacity)
    {
        int n = Math.Min(value == null ? 0 : value.Length, capacity - 1);
        for (int i = 0; i < n; i++) target[i] = value[i];
        target[n] = 0;
    }

    private static List<Dictionary<string, object>> ReadPlcFileData(IntPtr rows, uint count)
    {
        List<Dictionary<string, object>> list = new List<Dictionary<string, object>>();
        if (rows == IntPtr.Zero || count == 0 || count > 65536) return list;
        byte* b = (byte*)rows;
        for (int i = 0; i < count; i++)
        {
            PlcFileData* f = (PlcFileData*)(b + i * PlcFileDataStride);
            Dictionary<string, object> d = new Dictionary<string, object>();
            d["file_type"] = (int)f->FileType;
            d["name"] = ReadFixedU16(f->FileName, 257);
            d["drive_no"] = f->DriveNo;
            d["password"] = ReadFixedAscii(f->FilePassword, 33);
            d["size"] = (long)f->FileSize;
            list.Add(d);
        }
        return list;
    }

    private static List<Dictionary<string, object>> ReadPlcFiles(IntPtr rows, uint count)
    {
        List<Dictionary<string, object>> list = new List<Dictionary<string, object>>();
        if (rows == IntPtr.Zero || count == 0 || count > 65536) return list;
        byte* b = (byte*)rows;
        for (int i = 0; i < count; i++)
        {
            PlcFile* f = (PlcFile*)(b + i * PlcFileStride);
            Dictionary<string, object> d = new Dictionary<string, object>();
            d["file_type"] = (int)f->FileType;
            d["name"] = ReadFixedU16(f->FileName, 257);
            d["last_time"] = (int)f->LastTime;
            d["last_day"] = (int)f->LastDay;
            d["size"] = (long)f->FileSize;
            d["title"] = ReadFixedU16(f->TitleData, 129);
            list.Add(d);
        }
        return list;
    }

    private static unsafe void FillPlcFileData(ref PlcFileData f, Dictionary<string, object> d, string folder)
    {
        string name = Str(d, "name", "");
        string password = Str(d, "password", "");
        ulong size = 0;
        if (d.ContainsKey("size") && d["size"] != null) size = Convert.ToUInt64(d["size"]);
        else if (!string.IsNullOrEmpty(folder) && !string.IsNullOrEmpty(name))
        {
            string path = Path.Combine(folder, name);
            if (!File.Exists(path) && folder.EndsWith("$MELPRJ$", StringComparison.OrdinalIgnoreCase))
                path = Path.Combine(folder, name);
            if (File.Exists(path)) size = (ulong)new FileInfo(path).Length;
        }
        fixed (PlcFileData* p = &f)
        {
            p->FileType = (ushort)IntOf(d, "file_type", 0);
            WriteFixedU16(p->FileName, name, 257);
            p->DriveNo = IntOf(d, "drive_no", 0);
            for (int i = 0; i < 33; i++) p->FilePassword[i] = 0;
            byte[] pwd = Encoding.ASCII.GetBytes(password ?? "");
            for (int i = 0; i < Math.Min(pwd.Length, 32); i++) p->FilePassword[i] = pwd[i];
            p->FileSize = size;
        }
    }

    private string OnlineCall(Dictionary<string, object> req, string method, string argName, int def)
    {
        byte[] id = Unhex(Str(req, "id"));
        uint operation = (uint)IntOf(req, argName, def);
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<OnlineOpenDelegate>(Communication(), "Communication", method)(Communication(), idp, operation, out code);
        }
        return Json(Ok(hr, code, new Dictionary<string, object> { { "operation", operation } }));
    }

    private string OnlineOpen(Dictionary<string, object> req) { return OnlineCall(req, "OpenOnline", "operation", 0); }
    private string OnlineClose(Dictionary<string, object> req) { return OnlineCall(req, "CloseOnline", "operation", 0); }

    private string Logon(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<LogonDelegate>(Communication(), "Communication", "LogonToPlc")(Communication(), idp, out code);
        }
        return Json(Ok(hr, code, new Dictionary<string, object>()));
    }

    private string PlcRunStatus(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        ushort status = 0; int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<GetPlcRunStatusDelegate>(Communication(), "Communication", "GetPlcRunStatus")(Communication(), idp, out status, out code);
        }
        return Json(Ok(hr, code, new Dictionary<string, object> { { "status", (int)status } }));
    }

    private string PlcMode(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int mode = 0, code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<GetPlcModeDelegate>(Communication(), "Communication", "GetPlcMode")(Communication(), idp, out mode, out code);
        }
        return Json(Ok(hr, code, new Dictionary<string, object> { { "mode", mode } }));
    }

    private string SetStatusMode(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int status = IntOf(req, "status", 0);
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<SetPlcStatusModeDelegate>(Communication(), "Communication", "SetPlcStatusMode")(Communication(), idp, status, out code);
        }
        return Json(Ok(hr, code, new Dictionary<string, object> { { "status", status } }));
    }

    private string SetRunStatus(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        ushort target = (ushort)IntOf(req, "target", 0);
        ushort status = (ushort)IntOf(req, "status", 0);
        int netNo = IntOf(req, "net_no", 0), groupNo = IntOf(req, "group_no", 0);
        int clearMode = IntOf(req, "clear_mode", 0), signalMode = IntOf(req, "signal_mode", 0);
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<SetPlcRunStatusDelegate>(Communication(), "Communication", "SetPlcRunStatus")(
                Communication(), idp, target, status, netNo, groupNo, clearMode, signalMode, out code);
        }
        Dictionary<string, object> data = new Dictionary<string, object>();
        data["target"] = (int)target; data["status"] = (int)status;
        return Json(Ok(hr, code, data));
    }

    private string DownloadFiles(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        uint count; IntPtr rows; int code;
        fixed (byte* idp = id)
        {
            int hr = Method<GetFileListDelegate>(Project(), "Project", "GetFileListForDownload")(Project(), idp, out count, out rows, out code);
            List<Dictionary<string, object>> files = ReadPlcFileData(rows, count);
            try
            {
                Dictionary<string, object> data = new Dictionary<string, object>();
                data["count"] = count; data["files"] = files;
                return Json(Ok(hr, code, data));
            }
            finally { if (rows != IntPtr.Zero) Marshal.FreeCoTaskMem(rows); }
        }
    }

    private string PlcFileList(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int driveNo = IntOf(req, "drive_no", 0);
        uint count; IntPtr rows; int code;
        fixed (byte* idp = id)
        {
            int hr = Method<GetPlcFileListDelegate>(Communication(), "Communication", "GetPlcFileList")(Communication(), idp, driveNo, out count, out rows, out code);
            List<Dictionary<string, object>> files = ReadPlcFiles(rows, count);
            try
            {
                Dictionary<string, object> data = new Dictionary<string, object>();
                data["count"] = count; data["files"] = files;
                return Json(Ok(hr, code, data));
            }
            finally { if (rows != IntPtr.Zero) Marshal.FreeCoTaskMem(rows); }
        }
    }

    private string Download(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int writeMode = IntOf(req, "write_mode", 0);
        IList files = req.ContainsKey("files") ? req["files"] as IList : null;
        int code, hr;
        if (files == null)
        {
            // Default: download the whole file list GX Works3 computed for this project.
            uint count; IntPtr rows; int listCode;
            fixed (byte* idp = id)
            {
                int listHr = Method<GetFileListDelegate>(Project(), "Project", "GetFileListForDownload")(Project(), idp, out count, out rows, out listCode);
                if (listHr < 0 || listCode != 0)
                {
                    Dictionary<string, object> bad = new Dictionary<string, object> { { "list_hr", listHr }, { "list_code", listCode } };
                    return Json(Ok(listHr, listCode, bad));
                }
                try
                {
                    hr = Method<DownloadDelegate>(Communication(), "Communication", "Download")(
                        Communication(), idp, writeMode, count, (PlcFileData*)rows, out code);
                    Dictionary<string, object> data = new Dictionary<string, object>();
                    data["write_mode"] = writeMode; data["count"] = count;
                    return Json(Ok(hr, code, data));
                }
                finally { if (rows != IntPtr.Zero) Marshal.FreeCoTaskMem(rows); }
            }
        }
        int n = files.Count;
        PlcFileData[] arr = new PlcFileData[n == 0 ? 1 : n];
        for (int i = 0; i < n; i++)
        {
            Dictionary<string, object> d = files[i] as Dictionary<string, object>;
            if (d == null) return Json(Err("files[" + i + "] must be an object"));
            FillPlcFileData(ref arr[i], d, Str(req, "folder", ""));
        }
        fixed (byte* idp = id)
        fixed (PlcFileData* lp = arr)
        {
            hr = Method<DownloadDelegate>(Communication(), "Communication", "Download")(
                Communication(), idp, writeMode, (uint)n, lp, out code);
        }
        Dictionary<string, object> data2 = new Dictionary<string, object>();
        data2["write_mode"] = writeMode; data2["count"] = n;
        return Json(Ok(hr, code, data2));
    }

    private string Upload(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        IList files = req.ContainsKey("files") ? req["files"] as IList : null;
        if (files == null) return Json(Err("files is required"));
        int n = files.Count;
        PlcFileData[] arr = new PlcFileData[n == 0 ? 1 : n];
        for (int i = 0; i < n; i++)
        {
            Dictionary<string, object> d = files[i] as Dictionary<string, object>;
            if (d == null) return Json(Err("files[" + i + "] must be an object"));
            FillPlcFileData(ref arr[i], d, "") ;
        }
        int code, hr;
        fixed (byte* idp = id)
        fixed (PlcFileData* lp = arr)
        {
            hr = Method<UploadDelegate>(Communication(), "Communication", "Upload")(Communication(), idp, (uint)n, lp, out code);
        }
        return Json(Ok(hr, code, new Dictionary<string, object> { { "count", n } }));
    }

    private string UploadProject(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int driveNo = IntOf(req, "drive_no", 0);
        uint fileTypes = (uint)IntOf(req, "file_types", 0);
        string password = Str(req, "password", "");
        int dnavi = 0, code, hr;
        using (Bstr p = new Bstr(password))
        {
            fixed (byte* idp = id)
            {
                hr = Method<UploadProjectDelegate>(Communication(), "Communication", "UploadProject")(
                    Communication(), idp, driveNo, fileTypes, p.Ptr, out dnavi, out code);
            }
        }
        Dictionary<string, object> data = new Dictionary<string, object>();
        data["dnavi"] = dnavi;
        return Json(Ok(hr, code, data));
    }

    private string PlcFormatData(Dictionary<string, object> req, bool export)
    {
        byte[] id = Unhex(Str(req, "id"));
        string folder = Str(req, "folder", "");
        IList files = req.ContainsKey("files") ? req["files"] as IList : null;
        if (files == null) return Json(Err("files is required"));
        int n = files.Count;
        PlcFileData[] arr = new PlcFileData[n == 0 ? 1 : n];
        for (int i = 0; i < n; i++)
        {
            Dictionary<string, object> d = files[i] as Dictionary<string, object>;
            if (d == null) return Json(Err("files[" + i + "] must be an object"));
            FillPlcFileData(ref arr[i], d, folder);
        }
        int code, hr;
        string method = export ? "ExportPlcFormatData" : "ImportPlcFormatData";
        using (Bstr f = new Bstr(folder))
        {
            fixed (byte* idp = id)
            fixed (PlcFileData* lp = arr)
            {
                hr = Method<PlcFormatDataDelegate>(Project(), "Project", method)(Project(), idp, (uint)n, lp, f.Ptr, out code);
            }
        }
        Dictionary<string, object> data = new Dictionary<string, object> { { "count", n }, { "folder", folder } };
        return Json(Ok(hr, code, data));
    }

    private string HardwareConfig(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        SystemConfigInfo cfg = new SystemConfigInfo();
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<HardwareConfigDelegate>(Project(), "Project", "GetSystemHardwareConfiguration")(Project(), idp, &cfg, out code);
        }
        // 8 bases, each 98 ushorts: detail[0..2], power1[3..4], power2[5..6], slots[7 + 7*slot]
        ushort* u = (ushort*)(&cfg);
        List<object> bases = new List<object>();
        for (int b = 0; b < 8; b++)
        {
            ushort* basep = u + b * 98;
            Dictionary<string, object> bd = new Dictionary<string, object>();
            bd["slot_num"] = (int)basep[0];
            bd["series"] = (int)basep[1];
            bd["unit_code"] = (int)basep[2];
            bd["power1_series"] = (int)basep[3];
            bd["power1_unit_code"] = (int)basep[4];
            bd["power2_series"] = (int)basep[5];
            bd["power2_unit_code"] = (int)basep[6];
            List<object> slots = new List<object>();
            for (int s = 0; s < 13; s++)
            {
                ushort* sp = basep + 7 + s * 7;
                if (sp[0] == 0 && sp[1] == 0 && sp[2] == 0 && sp[5] == 0 && sp[6] == 0) continue;
                Dictionary<string, object> sd = new Dictionary<string, object>();
                sd["slot"] = s;
                sd["series"] = (int)sp[0];
                sd["io_num"] = (int)sp[1];
                sd["unit_kind"] = (int)sp[2];
                sd["unit_detail_kind"] = (int)sp[3];
                sd["xy"] = (int)sp[4];
                sd["unit_code"] = (int)sp[5];
                sd["ex_unit_code"] = (int)sp[6];
                slots.Add(sd);
            }
            bd["slots"] = slots;
            bases.Add(bd);
        }
        Dictionary<string, object> data = new Dictionary<string, object>();
        data["bases"] = bases;
        return Json(Ok(hr, code, data));
    }

    private string HardwareConfigFxv(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        SystemConfigInfoFxv cfg = new SystemConfigInfoFxv();
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<HardwareConfigFxvDelegate>(Project(), "Project", "GetSystemHardwareConfigurationFXV")(Project(), idp, &cfg, out code);
        }
        ushort* u = (ushort*)(&cfg);
        List<object> slots = new List<object>();
        for (int s = 0; s < 128; s++)
        {
            ushort* sp = u + s * 5;
            if (sp[0] == 0 && sp[1] == 0 && sp[2] == 0 && sp[3] == 0 && sp[4] == 0) continue;
            Dictionary<string, object> sd = new Dictionary<string, object>();
            sd["slot"] = s;
            sd["series"] = (int)(sp[0] & 0xFF);
            sd["in_num"] = (int)((sp[0] >> 8) & 0xFF);
            sd["out_num"] = (int)(sp[1] & 0xFF);
            sd["unit_kind"] = (int)((sp[1] >> 8) & 0xFF);
            sd["x"] = (int)(sp[2] & 0xFF);
            sd["y"] = (int)((sp[2] >> 8) & 0xFF);
            sd["unit_code"] = (int)sp[3];
            sd["ex_unit_code"] = (int)sp[4];
            slots.Add(sd);
        }
        Dictionary<string, object> data = new Dictionary<string, object>();
        data["slots"] = slots;
        return Json(Ok(hr, code, data));
    }

    private string ReadDevicesRun(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        List<string> bitDevs = ListOfStrings(req, "bits"), wordDevs = ListOfStrings(req, "words"),
            dwordDevs = ListOfStrings(req, "dwords"), qwordDevs = ListOfStrings(req, "qwords");
        if (bitDevs.Count + wordDevs.Count + dwordDevs.Count + qwordDevs.Count == 0) return Json(Err("no devices to read"));
        int errorCheck = IntOf(req, "error_check", 0);
        string bits = string.Join("\0", bitDevs.ToArray()) + "\0";
        string words = string.Join("\0", wordDevs.ToArray()) + "\0";
        string dwords = string.Join("\0", dwordDevs.ToArray()) + "\0";
        string qwords = string.Join("\0", qwordDevs.ToArray()) + "\0";
        ushort[] bv = new ushort[Math.Max(1, bitDevs.Count)], wv = new ushort[Math.Max(1, wordDevs.Count)];
        uint[] dv = new uint[Math.Max(1, dwordDevs.Count)];
        ulong[] qv = new ulong[Math.Max(1, qwordDevs.Count)];
        int openCode = 0, runCode = 0, closeCode = 0, hrOpen = 0, hrRun = 0, hrClose = 0;
        fixed (byte* idp = id)
        {
            hrOpen = Method<ReadOpenDelegate>(Communication(), "Communication", "DeviceReadOpen")(Communication(), idp, out openCode);
            if (hrOpen >= 0 && openCode == 0)
            {
                try
                {
                    fixed (char* bp = bits, wp = words, dp = dwords, qp = qwords)
                    fixed (ushort* bvp = bv, wvp = wv)
                    fixed (uint* dvp = dv)
                    fixed (ulong* qvp = qv)
                    {
                        hrRun = Method<ReadRunDelegate>(Communication(), "Communication", "DeviceReadRun")(
                            Communication(), idp, errorCheck, (uint)bitDevs.Count, (uint)wordDevs.Count, (uint)dwordDevs.Count, (uint)qwordDevs.Count,
                            (ushort*)bp, (ushort*)wp, (ushort*)dp, (ushort*)qp, bvp, wvp, dvp, qvp, out runCode);
                    }
                }
                finally
                {
                    hrClose = Method<ReadCloseDelegate>(Communication(), "Communication", "DeviceReadClose")(Communication(), idp, out closeCode);
                }
            }
        }
        List<object> bitsOut = new List<object>(), wordsOut = new List<object>(), dwordsOut = new List<object>(), qwordsOut = new List<object>();
        for (int i = 0; i < bitDevs.Count; i++) bitsOut.Add((int)bv[i]);
        for (int i = 0; i < wordDevs.Count; i++) wordsOut.Add((int)wv[i]);
        for (int i = 0; i < dwordDevs.Count; i++) dwordsOut.Add((long)dv[i]);
        for (int i = 0; i < qwordDevs.Count; i++) qwordsOut.Add((long)qv[i]);
        Dictionary<string, object> data = new Dictionary<string, object>();
        data["open"] = openCode; data["run"] = runCode; data["close"] = closeCode;
        data["bits"] = bitsOut; data["words"] = wordsOut; data["dwords"] = dwordsOut; data["qwords"] = qwordsOut;
        int hr = hrRun < 0 ? hrRun : (hrOpen < 0 ? hrOpen : hrClose);
        int rc = runCode != 0 ? runCode : (openCode != 0 ? openCode : closeCode);
        return Json(Ok(hr, rc, data));
    }

    private static List<string> ListOfStrings(Dictionary<string, object> req, string key)
    {
        List<string> list = new List<string>();
        IList raw = req.ContainsKey(key) ? req[key] as IList : null;
        if (raw != null) foreach (object o in raw) list.Add(Convert.ToString(o));
        return list;
    }

    private string MonitorAll(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        int action = IntOf(req, "action", 0);
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<MonitorAllDelegate>(Communication(), "Communication", "MonitorAll")(Communication(), idp, action, out code);
        }
        return Json(Ok(hr, code, new Dictionary<string, object> { { "action", action } }));
    }

    private string MonitorPou(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        string pou = Str(req, "pou", "");
        string fb = Str(req, "fb_instance", "");
        string location = Str(req, "location", "");
        int action = IntOf(req, "action", 0);
        int code, hr;
        using (Bstr p = new Bstr(pou))
        using (Bstr f = new Bstr(fb))
        using (Bstr l = new Bstr(location))
        {
            fixed (byte* idp = id)
            {
                hr = Method<MonitorPouDelegate>(Communication(), "Communication", "MonitorPOU")(
                    Communication(), idp, p.Ptr, f.Ptr, l.Ptr, action, out code);
            }
        }
        return Json(Ok(hr, code, new Dictionary<string, object> { { "action", action }, { "pou", pou } }));
    }

    private string ReadBuffer(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        ushort io = (ushort)IntOf(req, "io_number", 0);
        int start = IntOf(req, "start", 0);
        int size = IntOf(req, "size", 2);
        if (size <= 0 || size > 65536) return Json(Err("size must be 1..65536"));
        byte[] data = new byte[size];
        int code, hr;
        fixed (byte* idp = id)
        fixed (byte* dp = data)
        {
            hr = Method<ReadBufferMemoryDelegate>(Communication(), "Communication", "ReadBufferMemory")(Communication(), idp, io, start, size, dp, out code);
        }
        StringBuilder sb = new StringBuilder(size * 2);
        for (int i = 0; i < size; i++) sb.Append(data[i].ToString("x2"));
        return Json(Ok(hr, code, new Dictionary<string, object> { { "hex", sb.ToString() }, { "size", size } }));
    }

    private static byte[] ParseHex(string hex)
    {
        if (string.IsNullOrEmpty(hex)) return new byte[0];
        hex = hex.Replace(" ", "").Replace("-", "");
        if (hex.Length % 2 != 0) throw new ArgumentException("hex string has odd length");
        byte[] b = new byte[hex.Length / 2];
        for (int i = 0; i < b.Length; i++) b[i] = Convert.ToByte(hex.Substring(i * 2, 2), 16);
        return b;
    }
    private static string ToHex(byte[] data, int length)
    {
        StringBuilder sb = new StringBuilder(length * 2);
        for (int i = 0; i < length; i++) sb.Append(data[i].ToString("x2"));
        return sb.ToString();
    }

    private string SlmpOpen(Dictionary<string, object> req, bool open)
    {
        byte[] id = Unhex(Str(req, "id"));
        int code, hr;
        fixed (byte* idp = id)
        {
            hr = Method<NoArgDelegate>(Communication(), "Communication", open ? "SLMPCommunicationOpen" : "SLMPCommunicationClose")(
                Communication(), idp, out code);
        }
        return Json(Ok(hr, code, new Dictionary<string, object>()));
    }

    private string Slmp(Dictionary<string, object> req)
    {
        byte[] id = Unhex(Str(req, "id"));
        ushort io = (ushort)IntOf(req, "io", 0);
        ushort net = (ushort)IntOf(req, "network", 0);
        ushort station = (ushort)IntOf(req, "station", 0);
        ushort slmpStation = (ushort)IntOf(req, "slmp_station", 0);
        ushort command = (ushort)IntOf(req, "command", 0);
        ushort sub = (ushort)IntOf(req, "subcommand", 0);
        byte[] reqData = ParseHex(Str(req, "request", ""));
        uint resSize = (uint)IntOf(req, "response_size", 4096);
        uint recvSize = 0; IntPtr resData = IntPtr.Zero; ushort pduRc = 0; int code, hr;
        fixed (byte* idp = id)
        fixed (byte* rd = reqData)
        {
            hr = Method<SlmpExDelegate>(Communication(), "Communication", "ExecuteSLMPCommandEX")(
                Communication(), idp, io, net, station, slmpStation, command, sub, (uint)reqData.Length, rd, resSize,
                out recvSize, out resData, out pduRc, out code);
        }
        byte[] response = new byte[0];
        if (resData != IntPtr.Zero)
        {
            try
            {
                if (recvSize > 0)
                {
                    response = new byte[recvSize];
                    Marshal.Copy(resData, response, 0, (int)recvSize);
                }
            }
            finally { Marshal.FreeCoTaskMem(resData); }
        }
        Dictionary<string, object> data = new Dictionary<string, object>();
        data["pdu_rc"] = (int)pduRc;
        data["recv_size"] = recvSize;
        data["response"] = ToHex(response, response.Length);
        return Json(Ok(hr, code, data));
    }

    // ---------------- shutdown / dispose ----------------

    private string Shutdown()
    {
        ShouldExit = true;
        CloseAll();
        return Json(Ok(0, 0, new Dictionary<string, object>()));
    }

    private void CloseAll()
    {
        try
        {
            if (project != IntPtr.Zero)
            {
                foreach (string hex in openIds.ToArray())
                {
                    if (attachedIds.Contains(hex)) continue;
                    try
                    {
                        byte[] id = Unhex(hex);
                        int code;
                        fixed (byte* idp = id)
                            Method<CloseProjectDelegate>(Project(), "Project", "CloseProject")(Project(), idp, 0, out code);
                    }
                    catch { }
                }
            }
        }
        catch { }
        openIds.Clear();
    }

    public void Dispose()
    {
        try { CloseAll(); } catch { }
        try { if (product != IntPtr.Zero) Marshal.Release(product); } catch { }
        try { if (project != IntPtr.Zero) Marshal.Release(project); } catch { }
        try { if (session != IntPtr.Zero) Marshal.Release(session); } catch { }
        try { if (view != IntPtr.Zero) Marshal.Release(view); } catch { }
        try { if (communication != IntPtr.Zero) Marshal.Release(communication); } catch { }
        product = project = session = view = communication = IntPtr.Zero;
    }
}
