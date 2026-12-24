using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using Microsoft.Win32.SafeHandles;

namespace RemoteCli {
/// Keep the project and each parent open without delete sharing for the entire operation.
internal sealed class FilePaths : IDisposable {
    readonly List<SafeFileHandle> handles = new List<SafeFileHandle>();
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFileW(string name, uint access, uint share, IntPtr security, uint creation, uint flags, IntPtr template);

    public static void CheckName(string part) {
        if (String.IsNullOrWhiteSpace(part) || part.EndsWith(".") || part.EndsWith(" ") ||
            part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 ||
            Regex.IsMatch(part, @"\A(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]) *(?:\.|\z)", RegexOptions.IgnoreCase))
            throw new ArgumentException("文件名或路径无效");
    }
    public void Hold(string path) {
        var handle = CreateFileW(path, 0, 3, IntPtr.Zero, 3, 0x02200000, IntPtr.Zero);
        if (handle.IsInvalid) { handle.Dispose(); throw new ArgumentException("文件或文件夹不存在，或正被占用"); }
        handles.Add(handle);
        NoLink(path);
    }
    public static void NoLink(string path) {
        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new ArgumentException("不能操作链接或链接文件夹，请打开实际项目文件夹");
    }
    public static string Root(string root) {
        if (String.IsNullOrWhiteSpace(root)) throw new ArgumentException("项目文件夹无效");
        return TerminalAgent.RealPath(Path.GetFullPath(root.TrimEnd('\\') + "\\"));
    }
    public string Resolve(string root, string relative) {
        if (String.IsNullOrEmpty(relative)) throw new ArgumentException("请选择项目内的文件或文件夹");
        string[] parts = relative.Split('/');
        foreach (string part in parts) CheckName(part);
        string realRoot = Root(root);
        string parent = realRoot + "\\";
        for (int i = 0; i < parts.Length; i++) {
            if (i > 0) parent = Path.Combine(parent, parts[i - 1]);
            Hold(parent);
            string real = TerminalAgent.RealPath(parent);
            if (!String.Equals(real, realRoot, StringComparison.OrdinalIgnoreCase) && !real.StartsWith(realRoot + "\\", StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("路径不在项目文件夹内");
        }
        return Path.Combine(parent, parts.Last());
    }
    public void Dispose() { foreach (var handle in handles) handle.Dispose(); }
}

public static class FileOperations {
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateDirectoryW(string path, IntPtr security);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool MoveFileW(string source, string target);
    public static bool Handles(string action) {
        return action == "file_copy" || action == "file_move" || action == "file_mkdir" || action == "file_recycle";
    }
    public static string[] ShellPaths(string root, string action, string[] relative) {
        if (relative == null || relative.Length == 0 || relative.Length > 3000 ||
            (action != "copy" && (relative.Length != 1 || (action != "open" && action != "reveal"))))
            throw new ArgumentException("资源管理器操作无效");
        return relative.Select(name => {
            using (var held = new FilePaths()) {
                string path = action == "open" && name == "" ? FilePaths.Root(root) : held.Resolve(root, name);
                if (path.Length == 2) path += "\\";
                FilePaths.NoLink(path);
                if (action == "open" && !Directory.Exists(path)) throw new ArgumentException("只能打开文件夹");
                return path;
            }
        }).ToArray();
    }
    internal static ProcessStartInfo ExplorerStart(string path, bool select) {
        string exe = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe");
        string argument = path.Length == 3 && path.EndsWith("\\") ? path : "\"" + path + "\"";
        return new ProcessStartInfo(exe, (select ? "/select," : "") + argument) { UseShellExecute = false };
    }
    public static Dictionary<string, object> Run(string root, string action, string path, string to) {
        if (!Handles(action)) throw new ArgumentException("不支持此操作");
        using (var paths = new FilePaths()) {
            string source = paths.Resolve(root, path);
            if (action == "file_mkdir") CreateNew(source);
            else {
                FilePaths.NoLink(source);
                if (action == "file_recycle") Removal.Recycle(source);
                else {
                    string target = paths.Resolve(root, to);
                    string real = TerminalAgent.RealPath(source);
                    string parent = TerminalAgent.RealPath(Path.GetDirectoryName(target));
                    if (parent.Equals(real, StringComparison.OrdinalIgnoreCase) || parent.StartsWith(real + "\\", StringComparison.OrdinalIgnoreCase))
                        throw new ArgumentException("不能把文件夹放到自身或它的子文件夹里");
                    // A Windows case-only rename resolves to the existing name. MoveFileW never replaces a distinct target.
                    if (action == "file_move" && source != target && source.Equals(target, StringComparison.OrdinalIgnoreCase)
                        && Path.GetDirectoryName(source) == Path.GetDirectoryName(target)) {
                        if (!MoveFileW(source, target)) throw new IOException("无法更改文件名大小写");
                    } else {
                        if (File.Exists(target) || Directory.Exists(target)) throw new ArgumentException("已有同名文件或文件夹");
                        if (action == "file_move") Move(source, target);
                        else Copy(source, target);
                    }
                }
            }
            return new Dictionary<string, object> { { "path", action == "file_copy" || action == "file_move" ? to : path } };
        }
    }
    static void CreateNew(string path) {
        if (CreateDirectoryW(path, IntPtr.Zero)) return;
        if (Marshal.GetLastWin32Error() == 183) throw new ArgumentException("已有同名文件或文件夹");
        throw new IOException("无法新建文件夹");
    }
    static void Move(string source, string target) {
        if (Directory.Exists(source)) Directory.Move(source, target);
        else File.Move(source, target);
    }
    // Publish only a complete copy. All writes go into a private sibling of the requested target.
    static void Copy(string source, string target) {
        string temp = Path.Combine(Path.GetDirectoryName(target), ".remoteai-copy-" + Guid.NewGuid().ToString("N"));
        bool folder = Directory.Exists(source);
        bool created = false;
        try {
            CopyItem(source, temp, DateTime.UtcNow.AddSeconds(20), new byte[81920], () => created = true);
            Move(temp, target);
        } catch {
            if (created) {
                if (folder) Directory.Delete(temp, true); else File.Delete(temp);
            }
            throw;
        }
    }
    static void CopyItem(string source, string target, DateTime deadline, byte[] buffer, Action created) {
        using (var held = new FilePaths()) {
            held.Hold(source);
            if (Directory.Exists(source)) {
                CreateNew(target);
                if (created != null) created();
                held.Hold(target);
                foreach (var child in Directory.EnumerateFileSystemEntries(source)) {
                    string name = Path.GetFileName(child);
                    FilePaths.CheckName(name);
                    CopyItem(child, Path.Combine(target, name), deadline, buffer, null);
                }
            } else {
                using (var input = File.OpenRead(source))
                using (var output = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None)) {
                    if (created != null) created();
                    int n;
                    while ((n = input.Read(buffer, 0, buffer.Length)) > 0) {
                        CheckTime(deadline);
                        output.Write(buffer, 0, n);
                    }
                }
                File.SetLastWriteTimeUtc(target, File.GetLastWriteTimeUtc(source));
            }
            CheckTime(deadline);
        }
    }
    static void CheckTime(DateTime deadline) {
        if (DateTime.UtcNow > deadline) throw new ArgumentException("复制用时过长，请分批复制或在电脑上操作");
    }
}
}
