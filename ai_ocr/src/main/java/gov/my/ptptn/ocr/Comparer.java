package gov.my.ptptn.ocr;

import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.MatchResult;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Compares what the letter says with what the application says. A port of extract_ocr.py (ptai/ocr):
 * keep the two the same, or the scores stop being comparable with its accuracy report.
 */
public final class Comparer {
    private static final Map<String, Integer> MONTHS = months("JAN JANUARY JANUARI", "FEB FEBRUARY FEBRUARI",
            "MAR MARCH MAC", "APR APRIL", "MAY MEI", "JUN JUNE", "JUL JULY JULAI", "AUG AUGUST OGO OGOS",
            "SEP SEPT SEPTEMBER", "OCT OCTOBER OKT OKTOBER", "NOV NOVEMBER", "DEC DECEMBER DIS DISEMBER");

    private static final Pattern MYKAD = re("(?<!\\d)(\\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\\d|3[01])-?\\d{2}-?\\d{4})(?!\\d)");
    private static final Pattern RANGE = re("MIN|MAX|MAKSIMUM|\\d\\s*-\\s*\\d+\\s*(?:YEAR|YR|TAHUN|MONTH|BULAN)");
    private static final Pattern YEARS = re("(\\d+(?:\\.\\d+)?)(?:\\s+(\\d+)\\s*/\\s*(\\d+))?\\s*\\)?\\s*(?:YEARS?|YRS?|TAHUN)");
    private static final Pattern MONTH_COUNT = re("(\\d+)\\s*\\)?\\s*(?:MONTHS?|BULAN)");
    private static final Pattern DAY_FIRST = re("(?<!\\d)\\d{1,2}\\s*[/.-]\\s*(\\d{1,2})\\s*[/.-]\\s*(20\\d\\d)");
    private static final Pattern ISO = re("(20\\d\\d)-(\\d\\d)-\\d\\d");
    private static final Pattern YEAR_MONTH = re("(?<!\\d)(20\\d\\d)[-/]?(0[1-9]|1[0-2])(?![\\d/-])");
    private static final Pattern YEAR = re("(?<!\\d)20\\d\\d(?!\\d)");
    private static final Pattern WORD = re("[A-Z]+");
    private static final Pattern HONOURS = re("\\([^)]*\\)|\\b(HONOURS|HONORS|HONS|DENGAN KEPUJIAN|KEPUJIAN)\\b");

    private Comparer() {
    }

    /** true or false, or null when the two cannot be compared. */
    public static Boolean compare(String field, String found, String expected) {
        if (found == null || found.isEmpty() || expected == null || expected.isEmpty()) {
            return null;
        }
        switch (field) {
            case "ic":
                return digits(found).equals(digits(expected));
            case "level":
                return same(levelOf(found), levelOf(expected));
            case "study_mode":
                return same(modeOf(found), modeOf(expected));
            case "duration":
                return same(monthsOf(found), monthsOf(expected));
            case "intake": {
                Set<Integer> a = monthYears(found);
                Set<Integer> b = monthYears(expected);
                return a.isEmpty() || b.isEmpty() ? null : !Collections.disjoint(a, b);
            }
            case "programme_name":
                // a shorter name inside a longer one can be another programme, so no substring test
                return norm(HONOURS.matcher(upper(found)).replaceAll(" "))
                        .equals(norm(HONOURS.matcher(upper(expected)).replaceAll(" ")));
            default:
        }
        String a = squash(found);
        String b = squash(expected);
        if (field.equals("name")) {
            return a.equals(b);
        }
        // institution: letters often add or drop a campus name or an acronym
        return b.contains(a) || a.contains(b) || ratio(a, b) >= 0.85;
    }

    /** MyKad numbers (yymmdd-pb-####) printed in the text, also inside reference numbers. */
    public static Set<String> mykads(String text) {
        Set<String> found = new HashSet<>();
        MYKAD.matcher(text).results().forEach(m -> found.add(m.group(1).replace("-", "")));
        return found;
    }

    public static String digits(String s) {
        return re("\\D").matcher(s).replaceAll("");
    }

    /** Letters and digits only, upper case, without spaces. */
    public static String squash(String s) {
        return norm(s).replace(" ", "");
    }

    static String norm(String s) {
        return upper(s).replaceAll("[^A-Z0-9]+", " ").strip();
    }

    static String levelOf(String value) {
        String s = norm(value);
        String[][] levels = {{"Diploma", "DIPLOMA"}, {"PhD", "PHD|PH D|DOCTOR|DOKTOR|FALSAFAH"},
                {"Degree", "BACHELOR|DEGREE|IJAZAH|SARJANA MUDA"}, {"Master", "MASTER|SARJANA"},
                {"Foundation", "FOUNDATION|ASASI|MATRIKULASI"}};
        for (String[] level : levels) {
            if (Pattern.compile(level[1]).matcher(s).find()) {
                return level[0];
            }
        }
        return s.equals("OTHER") ? "Other" : null;
    }

    static String modeOf(String value) {
        String s = squash(value);
        String[][] modes = {{"distance", "DISTANCE|PJJ|ODL|JARAK"}, {"part", "PART|SEPARUH"}, {"full", "FULL|SEPENUH"}};
        for (String[] mode : modes) {
            if (Pattern.compile(mode[1]).matcher(s).find()) {
                return mode[0];
            }
        }
        return null;
    }

    /** Length of study in months. null if only semesters are given: their length varies. */
    static Integer monthsOf(String value) {
        String s = upper(value).replace(",", ".").replace("½", " 1/2");
        if (RANGE.matcher(s).find()) {
            return null; // a permitted range, not the length of this programme
        }
        Matcher years = YEARS.matcher(s);
        Matcher months = MONTH_COUNT.matcher(s);
        boolean hasYears = years.find();
        boolean hasMonths = months.find();
        if (!hasYears && !hasMonths) {
            return null;
        }
        double total = 0;
        if (hasYears) {
            double whole = Double.parseDouble(years.group(1));
            boolean fraction = years.group(2) != null && Double.parseDouble(years.group(3)) != 0;
            total = 12 * (whole + (fraction ? Double.parseDouble(years.group(2)) / Double.parseDouble(years.group(3)) : 0));
        }
        if (hasMonths) {
            total += Double.parseDouble(months.group(1));
        }
        return (int) Math.rint(total);
    }

    /** Months named in a date or intake, as year * 100 + month; empty when only a session or year is given. */
    static Set<Integer> monthYears(String value) {
        String s = upper(value);
        Set<Integer> found = new HashSet<>();
        DAY_FIRST.matcher(s).results().forEach(m -> add(found, m.group(2), m.group(1)));
        ISO.matcher(s).results().forEach(m -> add(found, m.group(1), m.group(2)));
        YEAR_MONTH.matcher(s).results().forEach(m -> add(found, m.group(1), m.group(2)));
        List<String> years = YEAR.matcher(s).results().map(MatchResult::group).toList();
        if (!years.isEmpty()) {
            WORD.matcher(s).results().map(m -> MONTHS.get(m.group())).filter(m -> m != null)
                    .forEach(m -> add(found, years.get(years.size() - 1), m.toString()));
        }
        return found;
    }

    private static void add(Set<Integer> found, String year, String month) {
        int m = Integer.parseInt(month);
        if (m >= 1 && m <= 12) {
            found.add(Integer.parseInt(year) * 100 + m);
        }
    }

    /** Python's difflib.SequenceMatcher(None, a, b).ratio(), for strings under 200 characters. */
    static double ratio(String a, String b) {
        int length = a.length() + b.length();
        return length == 0 ? 1 : 2.0 * matching(a, 0, a.length(), b, 0, b.length()) / length;
    }

    private static int matching(String a, int aLow, int aHigh, String b, int bLow, int bHigh) {
        int bestA = aLow;
        int bestB = bLow;
        int best = 0;
        int[] previous = new int[bHigh + 1];
        for (int i = aLow; i < aHigh; i++) {
            int[] current = new int[bHigh + 1];
            for (int j = bLow; j < bHigh; j++) {
                if (a.charAt(i) == b.charAt(j)) {
                    int size = current[j + 1] = previous[j] + 1;
                    if (size > best) {
                        best = size;
                        bestA = i - size + 1;
                        bestB = j - size + 1;
                    }
                }
            }
            previous = current;
        }
        return best == 0 ? 0 : best + matching(a, aLow, bestA, b, bLow, bestB)
                + matching(a, bestA + best, aHigh, b, bestB + best, bHigh);
    }

    private static Boolean same(Object a, Object b) {
        return a == null || b == null ? null : a.equals(b);
    }

    private static String upper(String s) {
        return s == null ? "" : s.toUpperCase(Locale.ROOT);
    }

    /** As Python: \d, \s and \b follow Unicode, so a no-break space from a PDF counts as a space. */
    private static Pattern re(String pattern) {
        return Pattern.compile(pattern, Pattern.UNICODE_CHARACTER_CLASS);
    }

    private static Map<String, Integer> months(String... names) {
        Map<String, Integer> months = new HashMap<>();
        for (int i = 0; i < names.length; i++) {
            for (String name : names[i].split(" ")) {
                months.put(name, i + 1);
            }
        }
        return months;
    }
}
