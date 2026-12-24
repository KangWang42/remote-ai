using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using RemoteCli;

public static class FileTransfersCheck {
    static void Require(bool ok, string what) { if (!ok) throw new Exception(what); }
    static void Refused(Action act) { try { act(); } catch (ArgumentException) { return; } catch (IOException) { return; } throw new Exception("Expected refusal"); }
    static Dictionary<string, object> Op(string action, string path, long size = 0, long offset = 0, string data = "", string id = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa") {
        return new Dictionary<string, object> { { "action", "file_upload_" + action }, { "path", path }, { "upload", id }, { "size", size }, { "offset", offset }, { "data", data } };
    }
    public static void Main(string[] args) {
        try { Run(args); }
        catch (Exception error) { Console.WriteLine(error.GetType().FullName + ": " + error.Message); throw; }
    }
    static void Run(string[] args) {
        string root = args[0]; Directory.CreateDirectory(root); Directory.CreateDirectory(Path.Combine(root, "子目录"));
        using (var files = new FileTransfers()) {
            string target = "子目录/手机文件.bin", path = Path.Combine(root, target);
            byte[] data = Enumerable.Range(0, 1600001).Select(i => (byte)(i % 251)).ToArray();
            files.Run(root, Op("start", target, data.Length));
            Require(!File.Exists(path), "partial file published");
            Refused(() => files.Run(root, Op("finish", target)));
            Refused(() => files.Run(root, Op("chunk", target, 0, 1, "YQ==")));
            Refused(() => files.Run(root, Op("chunk", target, 0, 0, "?!")));
            Refused(() => files.Run(root, Op("chunk", "wrong", 0, 0, "YQ==")));
            for (int at = 0; at < data.Length; at += TerminalAgent.FilePiece) {
                int count = Math.Min(TerminalAgent.FilePiece, data.Length - at);
                var reply = files.Run(root, Op("chunk", target, 0, at, Convert.ToBase64String(data, at, count)));
                Require(Convert.ToInt64(reply["offset"]) == at + count, "wrong offset");
            }
            files.Run(root, Op("finish", target));
            Require(File.ReadAllBytes(path).SequenceEqual(data), "bytes differ");
            Refused(() => files.Run(root, Op("start", target, 0)));
            Require(File.ReadAllBytes(path).SequenceEqual(data), "existing file replaced");
            foreach (string bad in new[] { "../outside", "/absolute", "C:/absolute", "x\\bad", "a:stream", "NUL.txt", "COM1", "LPT¹.txt", "trailing.", "../子目录/new", "missing/file" })
                Refused(() => files.Run(root, Op("start", bad, 0)));
            Refused(() => files.Run(root, Op("start", "large", FileTransfers.Limit + 1)));
            files.Run(root, Op("start", "empty", 0)); files.Run(root, Op("finish", "empty"));
            Require(new FileInfo(Path.Combine(root, "empty")).Length == 0, "empty file");
            files.Run(root, Op("start", "cancelled", 1));
            files.Run(root, Op("chunk", "cancelled", 0, 0, "YQ=="));
            files.Run(root, Op("cancel", "cancelled")); files.Run(root, Op("cancel", "cancelled"));
            Require(!File.Exists(Path.Combine(root, "cancelled")), "cancelled file published");
            files.Run(root, Op("start", "race", 0)); File.WriteAllText(Path.Combine(root, "race"), "keep");
            Refused(() => files.Run(root, Op("finish", "race")));
            Require(File.ReadAllText(Path.Combine(root, "race")) == "keep", "racing file replaced");
            files.Run(root, Op("start", "子目录/locked", 0));
            Refused(() => Directory.Move(Path.Combine(root, "子目录"), Path.Combine(root, "moved")));
            files.Expire(DateTime.UtcNow.AddMinutes(11));
            Refused(() => files.Run(root, Op("finish", "子目录/locked")));
            Require(!Directory.GetFiles(root, ".remoteai-upload-*", SearchOption.AllDirectories).Any(), "expired uploads leaked");
            for (int i = 0; i < 4; i++) files.Run(root, Op("start", "pending" + i, 0, 0, "", i.ToString("x32")));
            Refused(() => files.Run(root, Op("start", "fifth")));
            using (var independent = new FileTransfers()) { independent.Run(root, Op("start", "independent")); independent.Run(root, Op("finish", "independent")); }
            for (int i = 0; i < 4; i++) files.Run(root, Op("cancel", "pending" + i, 0, 0, "", i.ToString("x32")));
            string screenshot = ".remote-ai/attachments/20261121-123456-a1b2c3.png";
            files.Run(root, Op("start", screenshot, 3, 0, "", "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"), false);
            files.Run(root, Op("chunk", screenshot, 3, 0, "YWJj", "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"), false);
            files.Run(root, Op("finish", screenshot, 3, 3, "", "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"), false);
            Require(File.Exists(Path.Combine(root, screenshot.Replace('/', Path.DirectorySeparatorChar))), "attachment upload missing");
            Require(File.ReadAllText(Path.Combine(root, ".remote-ai", ".gitignore")) == "*", "attachment gitignore");
            var images = Attachments.Read(root, new object[] { screenshot });
            Require(images.Count == 1 && images[0].Data.SequenceEqual(new byte[] { 97, 98, 99 }), "attachment read");
            Require(Attachments.WithText("hello", images).Contains("\u9644\u56fe\uff1a" + images[0].AbsolutePath), "attachment text");
            Require(Attachments.ClaudeContent("hello", images).Count == 2, "claude image block");
            Require(Attachments.WithText("hello", images).Contains(images[0].AbsolutePath), "codex text fallback");
            Require(Convert.ToString(((Dictionary<string, object>)Attachments.AcpContent("hello", images)[1])["type"]) == "image", "acp image block");
            string document = ".remote-ai/attachments/20261121-123456-abcdef-会议记录.txt";
            files.Run(root, Op("start", document, 3));
            files.Run(root, Op("chunk", document, 3, 0, "YWJj"));
            files.Run(root, Op("finish", document, 3, 3));
            var mixed = Attachments.Read(root, new object[] { document, screenshot });
            Require(File.ReadAllText(mixed[0].AbsolutePath) == "abc" && mixed[0].Data == null, "document available by path");
            Require(Attachments.WithText("总结", mixed).Contains("附件：" + mixed[0].AbsolutePath), "document reference");
            Require(Attachments.ClaudeContent("总结", mixed).Count == 2 && Attachments.AcpContent("总结", mixed).Count == 2, "only the picture becomes an image block");
            foreach (string bad in new[] {
                ".remote-ai/attachments/20261121-123456-a1b2c3.txt",
                ".remote-ai/attachments/20261121-123456-A1b2c3.png",
                ".remote-ai/attachments/20261121-123456-a1b2c3.png/extra",
                "../.remote-ai/attachments/20261121-123456-a1b2c3.png",
                ".remote-ai/attachments/missing.png"
            }) Refused(() => Attachments.Read(root, new object[] { bad }));
            Refused(() => Attachments.Read(root, new object[] { screenshot, screenshot, screenshot, screenshot, screenshot }));
        }
        Require(!Directory.GetFiles(root, ".remoteai-upload-*", SearchOption.AllDirectories).Any(), "temporary files leaked");
        FileOperations.Run(root, "file_mkdir", "资料", "");
        FileOperations.Run(root, "file_copy", "子目录", "资料/副本");
        Require(File.ReadAllBytes(Path.Combine(root, "资料/副本/手机文件.bin")).SequenceEqual(File.ReadAllBytes(Path.Combine(root, "子目录/手机文件.bin"))), "folder copy");
        FileOperations.Run(root, "file_move", "资料/副本", "已改名");
        var shell = FileOperations.ShellPaths(root, "copy", new[] { "已改名", "已改名/手机文件.bin" });
        Require(shell.Length == 2 && Directory.Exists(shell[0]) && File.Exists(shell[1]), "native shell selection");
        Require(FileOperations.ShellPaths(root, "open", new[] { "" }).Single() == TerminalAgent.RealPath(root), "project root");
        string drive = Path.GetPathRoot(root);
        Require(FileOperations.ShellPaths(drive, "open", new[] { "" }).Single() == drive, "drive root");
        var folder = FileOperations.ExplorerStart(FileOperations.ShellPaths(root, "open", new[] { "已改名" }).Single(), false);
        Require(folder.Arguments == "\"" + shell[0] + "\"" && Path.IsPathRooted(folder.FileName) && !folder.UseShellExecute, "open folder");
        var reveal = FileOperations.ExplorerStart(FileOperations.ShellPaths(root, "reveal", new[] { "已改名/手机文件.bin" }).Single(), true);
        Require(reveal.Arguments == "/select,\"" + shell[1] + "\"", "locate file");
        Refused(() => FileOperations.ShellPaths(root, "copy", new[] { "已改名", "../outside" }));
        Refused(() => FileOperations.ShellPaths(root, "open", new[] { "已改名/手机文件.bin" }));
        Refused(() => FileOperations.ShellPaths(root, "open", new[] { "missing" }));
        Refused(() => FileOperations.ShellPaths(root, "open", new[] { "", "资料" }));
        Refused(() => FileOperations.ShellPaths(root, "reveal", new[] { "" }));
        Refused(() => FileOperations.ShellPaths(root, "run", new[] { "已改名" }));
        FileOperations.Run(root, "file_move", "已改名/手机文件.bin", "已改名/手机文件.BIN");
        Require(Path.GetFileName(Directory.GetFiles(shell[0]).Single()) == "手机文件.BIN", "rename extension case");
        FileOperations.Run(root, "file_mkdir", "Report", "");
        FileOperations.Run(root, "file_move", "Report", "report");
        Require(Directory.GetDirectories(root).Any(p => Path.GetFileName(p) == "report"), "rename directory case");
        Require(!Directory.Exists(Path.Combine(root, "资料/副本")) && Directory.Exists(Path.Combine(root, "已改名")), "folder move");
        foreach (string bad in new[] { "", ".", "../outside", "CON", "a:n", "/x", "missing/name", "资料/名字.", "资料", "子目录/自身" }) {
            Refused(() => FileOperations.Run(root, "file_copy", "子目录", bad));
            Refused(() => FileOperations.Run(root, "file_move", "子目录", bad));
        }
        Refused(() => FileOperations.Run(root, "file_mkdir", "资料", ""));
        Refused(() => FileOperations.Run(root, "file_recycle", "", ""));
        Require(!Directory.GetFileSystemEntries(root, ".remoteai-copy-*").Any(), "copy staging leaked");
        Console.WriteLine("Windows uploads and file management: bytes, paths, names, parent locks, conflicts, folder copies, moves and cleanup passed");
    }
}
