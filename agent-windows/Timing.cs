using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace RemoteCli {
/// When something the owner set is due: once at a moment, every day (or on some days of the week) at an hour, or
/// every so many minutes, all by this computer's clock. What is done then is told by whoever keeps it: a question
/// asked of a conversation (Schedules.cs), a robot's work (Robots.cs).
public class Timing {
    public const string Once = "once", Daily = "daily", Every = "every";
    public string Kind = Once, Time = "";
    public int[] Days = new int[0];         // a daily one: the days of the week, 1 Monday to 7 Sunday; none for every day
    public long At, Next;                   // milliseconds since 1970: when a single one is due; when it is due next
    public int Minutes;
    public bool On = true;

    public static long Ms(DateTime utc) { return (long)(utc - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds; }
    static int IsoDay(DateTime day) { return day.DayOfWeek == DayOfWeek.Sunday ? 7 : (int)day.DayOfWeek; }

    /// When it is due next after `now`: 0 for a single one whose time has passed, or one that is off.
    public long NextAfter(DateTime now) {
        if (!On) return 0;
        if (Kind == Once) return At > Ms(now.ToUniversalTime()) ? At : 0;
        if (Kind == Every) return Ms(now.ToUniversalTime().AddMinutes(Minutes));
        DateTime local = now.ToLocalTime(), at = local.Date.Add(TimeSpan.ParseExact(Time, @"hh\:mm", CultureInfo.InvariantCulture));
        if (at <= local) at = at.AddDays(1);
        // on the first of its days of the week from then on
        while (Days.Length > 0 && Array.IndexOf(Days, IsoDay(at)) < 0) at = at.AddDays(1);
        return Ms(at.ToUniversalTime());
    }
    /// It has come due and is seen to: on to its next time, a single one is switched off.
    public void Pass(DateTime now) {
        if (Kind == Once) { On = false; Next = 0; } else Next = NextAfter(now);
    }

    /// Days of the week as they are given ("1,2,3,4,5", or a list of numbers): each of 1 to 7 once, in order; all
    /// seven are every day, and so none. Null where one is not a day of the week.
    public static int[] WeekDays(object given) {
        var list = given as System.Collections.IEnumerable;
        IEnumerable<string> words = given == null ? new string[0] : given is string ? ((string)given).Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries)
            : list != null ? list.Cast<object>().Select(one => Convert.ToString(one, CultureInfo.InvariantCulture)) : new[] { Convert.ToString(given, CultureInfo.InvariantCulture) };
        var days = new SortedSet<int>();
        foreach (string word in words) { int day; if (!Int32.TryParse(word.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out day) || day < 1 || day > 7) return null; days.Add(day); }
        return days.Count == 7 ? new int[0] : days.ToArray();
    }

    /// Takes the time from what the phone gave (`kind`, `time`, `days`, `at`, `minutes`, `on`) and says in words what
    /// is wrong with it; `Next` is set from `now`.
    public void Take(IDictionary<string, object> given, DateTime now) {
        Func<string, string> word = name => { object value; return given.TryGetValue(name, out value) && value != null ? Convert.ToString(value, CultureInfo.InvariantCulture) : ""; };
        object days; long at; int minutes; TimeSpan time;
        Kind = word("kind"); Time = word("time"); On = word("on") != "False";
        Int64.TryParse(word("at"), out at); Int32.TryParse(word("minutes"), out minutes);
        At = at; Minutes = minutes;
        Days = WeekDays(given.TryGetValue("days", out days) ? days : null);
        if (Days == null) throw new ArgumentException("星期需在周一到周日之间");
        if (Kind != Daily) Days = new int[0];
        if (Kind == Once) { if (On && (At <= Ms(now.ToUniversalTime()) || At > Ms(now.ToUniversalTime().AddDays(366)))) throw new ArgumentException("时间需在现在之后、一年之内"); }
        else if (Kind == Daily) { if (!TimeSpan.TryParseExact(Time, @"hh\:mm", CultureInfo.InvariantCulture, out time)) throw new ArgumentException("每天的时间需写成 09:30 这样"); }
        else if (Kind == Every) { if (Minutes < 5 || Minutes > 10080) throw new ArgumentException("间隔需在 5 分钟到 7 天之间"); }
        else throw new ArgumentException("重复方式无效");
        Next = NextAfter(now);
    }
    /// The time as it is kept, and as the phone is told of it.
    public void Write(IDictionary<string, object> into) {
        into["kind"] = Kind; into["time"] = Time; into["at"] = At; into["minutes"] = Minutes; into["days"] = Days.Clone(); into["on"] = On; into["next"] = Next;
    }
}
}
