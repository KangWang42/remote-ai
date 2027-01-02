using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.RegularExpressions;

namespace RemoteCli {
// Keep in step with title and sameGoal in web/ui/work-state.js.
internal static class TaskGoals {
    static readonly Regex Prefix = new Regex(@"^(?:【[^】]{0,20}】|目标\s*[:：]|任务\s*[:：]|请你?|麻烦|帮我|帮忙|我想要?|现在|目前|看一?下|看看)\s*");
    static readonly Regex Listing = new Regex(@"\s*(?:存在|有)(?:着)?(?:以下|如下|下面|这些|一些|几个|很多)(?:的)?(?:几个)?(问题|需求|情况).*$", RegexOptions.CultureInvariant);
    static readonly Regex Aside = new Regex(@"\s+(?=(?:比如|例如|为什么|就是|然后|还有|另外|顺便|\d{1,2}\s*[.、．)）]?\s*[^\d\s.%a-z])).*$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    static IEnumerable<string> Signs(string text, bool plain) {
        for (int i = 0; i < text.Length;) {
            int n = Char.IsSurrogatePair(text, i) ? 2 : 1;
            var category = CharUnicodeInfo.GetUnicodeCategory(text, i);
            if (!plain || category <= UnicodeCategory.OtherLetter ||
                    category >= UnicodeCategory.DecimalDigitNumber && category <= UnicodeCategory.OtherNumber)
                yield return text.Substring(i, n);
            i += n;
        }
    }

    internal static string Title(string goal) {
        string text = Regex.Replace(goal ?? "", @"```[\s\S]*?```", " ");
        text = Regex.Replace(Regex.Replace(text, @"https?://\S+", " "), @"[\s\uFEFF]+", " ").Trim();
        for (;;) {
            string next = Prefix.Replace(text, "");
            if (next == text || next.Length == 0) break;
            text = next;
        }
        foreach (var rest in new[] { Listing, Aside }) {
            string next = rest.Replace(text, m => m.Groups[1].Value);
            if (Signs(next, true).Sum(c => c.Length) >= 4) text = next;
        }
        var clause = Regex.Split(text, @"[。！？!?；;\n]|[，,:：](?=.{6})").Select(p => p.Trim())
            .FirstOrDefault(p => Signs(p, true).Sum(c => c.Length) >= 4) ?? text;
        var signs = Signs(clause, false).ToArray();
        int room = 40, end = 0;
        while (end < signs.Length && (room -= Char.ConvertToUtf32(signs[end], 0) < 0x250 ? 1 : 2) >= 0) end++;
        return end < signs.Length ? String.Concat(signs.Take(end - 1)).TrimEnd() + "…" : clause.Length == 0 ? "未命名任务" : clause;
    }

    internal static bool Same(string one, string other) {
        var a = Signs((one ?? "").ToLowerInvariant(), true).ToArray();
        var b = Signs((other ?? "").ToLowerInvariant(), true).ToArray();
        if (a.Length == 0 || b.Length == 0) return false;
        if (a.SequenceEqual(b)) return true;
        if (a.Length < 12 || b.Length < 12) return false;
        var counts = new Dictionary<string, int>();
        int shared = 0, count;
        for (int i = 1; i < a.Length; i++) {
            string pair = a[i - 1] + a[i];
            counts.TryGetValue(pair, out count);
            counts[pair] = count + 1;
        }
        for (int i = 1; i < b.Length; i++) {
            string pair = b[i - 1] + b[i];
            if (counts.TryGetValue(pair, out count) && count > 0) { shared++; counts[pair]--; }
        }
        return 5 * shared >= 2 * (a.Length + b.Length - 2);
    }
}
}
