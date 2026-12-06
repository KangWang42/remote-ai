package io.github.kangwang42.remotecli;

public final class ShellGrantsCheck {
    public static void main(String[] args) {
        String json = ShellGrants.descriptorJson("1.41.1", "apk-v2", true, true);
        if (!json.contains("\"platform\":\"android\"")) throw new AssertionError("missing platform: " + json);
        if (!json.contains("\"native.speech.dictation\"")) throw new AssertionError("missing dictation grant: " + json);
        if (!json.contains("\"native.notifications\"")) throw new AssertionError("missing notifications grant: " + json);

        String noSpeech = ShellGrants.descriptorJson("1.41.1", "apk-v2", false, false);
        if (noSpeech.contains("native.speech.dictation")) throw new AssertionError("unexpected dictation grant: " + noSpeech);

        ShellGrants.SwapSafety legacy = ShellGrants.evaluateSwapSafetyJson("null");
        if (!legacy.safe) throw new AssertionError("legacy null must be safe");

        ShellGrants.SwapSafety safe = ShellGrants.evaluateSwapSafetyJson("\"{\\\"safe\\\":true,\\\"reasons\\\":[]}\"");
        if (!safe.safe) throw new AssertionError("safe json should allow swap");

        ShellGrants.SwapSafety blocked = ShellGrants.evaluateSwapSafetyJson("\"{\\\"safe\\\":false,\\\"reasons\\\":[\\\"unsent_draft\\\"]}\"");
        if (blocked.safe || !"unsent_draft".equals(blocked.reason)) {
            throw new AssertionError("expected unsent_draft block, got safe=" + blocked.safe + " reason=" + blocked.reason);
        }

        String report = ShellGrants.formatDiagnosticsReport(
            "Office PC",
            "https://relay.example.com/c/0123456789abcdef0123#p=secret123",
            "http://192.168.1.10:18080?ticket=abc",
            "局域网直连",
            "env-123",
            3,
            "连接超时"
        );
        if (report.contains("secret123") || report.contains("ticket=abc") || report.contains("0123456789abcdef0123")) {
            throw new AssertionError("diagnostics leaked sensitive material: " + report);
        }
        if (!report.contains("公共中转 (/c/****)") || !report.contains("Office PC")) {
            throw new AssertionError("unexpected diagnostics report: " + report);
        }
        System.out.println("OK ShellGrantsCheck");
    }
}
