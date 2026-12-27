package org.isoron.uhabits.core.models

import org.isoron.platform.time.DayOfWeek
import org.isoron.platform.time.LocalDate
import org.isoron.uhabits.core.ui.screens.habits.show.views.BarCardPresenter
import org.isoron.uhabits.core.ui.screens.habits.show.views.FrequencyCardPresenter
import org.isoron.uhabits.core.ui.screens.habits.show.views.HistoryCardPresenter
import org.isoron.uhabits.core.ui.screens.habits.show.views.OverviewCardPresenter
import org.isoron.uhabits.core.ui.screens.habits.show.views.ScoreCardPresenter
import org.isoron.uhabits.core.ui.screens.habits.show.views.TargetCardPresenter
import org.isoron.uhabits.core.ui.views.LightTheme
import org.isoron.uhabits.core.ui.views.Theme
import org.isoron.uhabits.core.utils.DateUtils
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.util.Calendar
import java.util.Locale
import java.util.TimeZone

/**
 * Generates a golden fixture from Loop's real Kotlin statistics and detail-screen
 * presenters. The Python MCP port is tested against this file in
 * mcp-server/tests/test_kotlin_parity.py.
 */
class LoopStatsGoldenTest {

    private val theme: Theme = LightTheme()

    @Before
    fun setUp() {
        DateUtils.setFixedLocalTime(FIXED_LOCAL_TIME)
        DateUtils.setFixedTimeZone(TimeZone.getTimeZone("GMT"))
        DateUtils.setFixedLocale(Locale.US)
        DateUtils.setStartDayOffset(0, 0)
    }

    @After
    fun tearDown() {
        DateUtils.setFixedLocalTime(null)
        DateUtils.setFixedTimeZone(null)
        DateUtils.setFixedLocale(null)
        DateUtils.setStartDayOffset(0, 0)
    }

    @Test
    fun writesGoldenFixtureAndChecksCoreLogic() {
        val today = DateUtils.getTodayWithOffset()
        assertEquals("2015-01-25", iso(today))

        val dailyBoolean = buildDailyBoolean(today)
        val weeklyBoolean = buildWeeklyBoolean(today)
        val numericalAtLeast = buildNumericalAtLeast(today)
        val numericalAtMost = buildNumericalAtMost(today)
        val numericalWeekly = buildNumericalWeekly(today)

        val habits = listOf(
            dailyBoolean,
            weeklyBoolean,
            numericalAtLeast,
            numericalAtMost,
            numericalWeekly,
        )
        habits.forEach { it.recompute() }

        assertCoreExpectations(
            today,
            dailyBoolean,
            weeklyBoolean,
            numericalAtLeast,
            numericalAtMost,
            numericalWeekly,
        )

        val repoRoot = findRepoRoot()
        val output = File(repoRoot, "mcp-server/tests/fixtures/kotlin_golden.json")
        output.parentFile.mkdirs()
        output.writeText(buildFixtureJson(habits, today), Charsets.UTF_8)
        assertTrue(output.length() > 1000)
    }

    private fun assertCoreExpectations(
        today: Timestamp,
        dailyBoolean: Habit,
        weeklyBoolean: Habit,
        numericalAtLeast: Habit,
        numericalAtMost: Habit,
        numericalWeekly: Habit,
    ) {
        // Daily boolean: computed entries preserve SKIP/NO/UNKNOWN and notes.
        assertEquals(Entry.YES_MANUAL, dailyBoolean.computedEntries.get(today).value)
        assertEquals(Entry.SKIP, dailyBoolean.computedEntries.get(today.minus(1)).value)
        assertEquals(Entry.UNKNOWN, dailyBoolean.computedEntries.get(today.minus(5)).value)
        val noteOnly = dailyBoolean.computedEntries.get(today.minus(15))
        assertEquals(Entry.UNKNOWN, noteOnly.value)
        assertEquals("note only", noteOnly.notes)
        val dailyLongest = dailyBoolean.streaks.getBest(1).first()
        assertEquals(4, dailyLongest.length)
        assertEquals(today.minus(9), dailyLongest.end)
        assertEquals(9L, OverviewCardPresenter.buildState(dailyBoolean, theme).totalCount)
        assertNotNull(dailyBoolean.reminder)

        // Weekly boolean: auto entries fill intervals, extend into tomorrow, and
        // NO inside an auto interval becomes YES_AUTO (Loop's exact behavior).
        assertNotNull(weeklyBoolean.reminder)
        assertEquals(Entry.YES_AUTO, weeklyBoolean.computedEntries.get(today.minus(4)).value)
        assertEquals(Entry.SKIP, weeklyBoolean.computedEntries.get(today.minus(3)).value)
        assertEquals(Entry.YES_AUTO, weeklyBoolean.computedEntries.get(today.minus(10)).value)
        assertEquals(Entry.SKIP, weeklyBoolean.computedEntries.get(today.minus(20)).value)
        assertEquals(Entry.YES_AUTO, weeklyBoolean.computedEntries.get(today.plus(1)).value)
        assertEquals(Entry.NO, weeklyBoolean.originalEntries.get(today.minus(10)).value)

        // Numerical habits copy original entries exactly.
        assertEquals(
            numericalAtLeast.originalEntries.getKnown().size,
            numericalAtLeast.computedEntries.getKnown().size,
        )
        assertEquals(10000, numericalAtLeast.computedEntries.get(today).value)
        assertEquals(
            numericalAtMost.originalEntries.getKnown().size,
            numericalAtMost.computedEntries.getKnown().size,
        )
        assertEquals(1500, numericalAtMost.computedEntries.get(today).value)
        assertEquals(
            numericalWeekly.originalEntries.getKnown().size,
            numericalWeekly.computedEntries.getKnown().size,
        )
        val weeklyTarget = TargetCardPresenter.buildState(numericalWeekly, Calendar.SUNDAY, theme)
        assertEquals(listOf(7, 30, 91, 365), weeklyTarget.intervals)
        assertEquals(4, weeklyTarget.values.size)
        assertEquals(4, weeklyTarget.targets.size)
    }

    private fun buildDailyBoolean(today: Timestamp): Habit {
        val h = habit(
            uuid = "11111111111111111111111111111111",
            name = "Daily Walk",
            question = "Did you walk today?",
            description = "Walk at least a little every day.",
            color = 8,
            reminder = Reminder(8, 30, WeekdayList.EVERY_DAY),
        )
        h.originalEntries.add(Entry(today, Entry.YES_MANUAL, "morning"))
        h.originalEntries.add(Entry(today.minus(1), Entry.SKIP, "sick"))
        h.originalEntries.add(Entry(today.minus(2), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(3), Entry.NO))
        h.originalEntries.add(Entry(today.minus(4), Entry.YES_MANUAL, "walk"))
        // day -5 intentionally missing
        h.originalEntries.add(Entry(today.minus(6), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(7), Entry.SKIP))
        h.originalEntries.add(Entry(today.minus(8), Entry.NO))
        h.originalEntries.add(Entry(today.minus(9), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(10), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(11), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(12), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(14), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(15), Entry.UNKNOWN, "note only"))
        return h
    }

    private fun buildWeeklyBoolean(today: Timestamp): Habit {
        val h = habit(
            uuid = "22222222222222222222222222222222",
            name = "Gym",
            question = "Did you go to the gym?",
            description = "Three sessions per week.",
            frequency = Frequency(3, 7),
            color = 3,
            position = 1,
            reminder = Reminder(18, 0, WeekdayList(0b0011111)),
        )
        h.originalEntries.add(Entry(today, Entry.YES_MANUAL, "legs"))
        h.originalEntries.add(Entry(today.minus(1), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(3), Entry.SKIP, "rest"))
        h.originalEntries.add(Entry(today.minus(5), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(8), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(10), Entry.NO))
        h.originalEntries.add(Entry(today.minus(11), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(14), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(15), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(18), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(20), Entry.SKIP))
        h.originalEntries.add(Entry(today.minus(21), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(25), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(26), Entry.YES_MANUAL))
        h.originalEntries.add(Entry(today.minus(28), Entry.YES_MANUAL))
        return h
    }

    private fun buildNumericalAtLeast(today: Timestamp): Habit {
        val h = habit(
            uuid = "33333333333333333333333333333333",
            name = "Water",
            question = "How many glasses of water?",
            description = "Drink enough water.",
            color = 10,
            position = 2,
            type = HabitType.NUMERICAL,
            targetType = NumericalHabitType.AT_LEAST,
            targetValue = 8.0,
            unit = "glasses",
        )
        h.originalEntries.add(Entry(today, 10000, "hot day"))
        h.originalEntries.add(Entry(today.minus(1), 8000))
        h.originalEntries.add(Entry(today.minus(2), 5000))
        h.originalEntries.add(Entry(today.minus(3), Entry.SKIP))
        h.originalEntries.add(Entry(today.minus(4), 12000))
        h.originalEntries.add(Entry(today.minus(5), 0))
        h.originalEntries.add(Entry(today.minus(6), 7500))
        // day -7 intentionally missing
        h.originalEntries.add(Entry(today.minus(8), 4000))
        h.originalEntries.add(Entry(today.minus(9), 8500))
        h.originalEntries.add(Entry(today.minus(10), 9000))
        h.originalEntries.add(Entry(today.minus(11), Entry.SKIP, "travel"))
        return h
    }

    private fun buildNumericalAtMost(today: Timestamp): Habit {
        val h = habit(
            uuid = "44444444444444444444444444444444",
            name = "Junk food",
            question = "How many servings of junk food?",
            description = "Keep it low.",
            color = 0,
            position = 3,
            type = HabitType.NUMERICAL,
            targetType = NumericalHabitType.AT_MOST,
            targetValue = 2.0,
            unit = "servings",
        )
        h.originalEntries.add(Entry(today, 1500))
        h.originalEntries.add(Entry(today.minus(1), 0))
        h.originalEntries.add(Entry(today.minus(2), 3000))
        h.originalEntries.add(Entry(today.minus(3), 2000))
        h.originalEntries.add(Entry(today.minus(4), Entry.SKIP))
        h.originalEntries.add(Entry(today.minus(5), 1000, "small"))
        h.originalEntries.add(Entry(today.minus(6), 4000))
        h.originalEntries.add(Entry(today.minus(7), 500))
        h.originalEntries.add(Entry(today.minus(8), 2500))
        h.originalEntries.add(Entry(today.minus(9), 0))
        h.originalEntries.add(Entry(today.minus(10), 2000))
        h.originalEntries.add(Entry(today.minus(11), Entry.SKIP))
        h.originalEntries.add(Entry(today.minus(12), 1000))
        return h
    }

    private fun buildNumericalWeekly(today: Timestamp): Habit {
        val h = habit(
            uuid = "55555555555555555555555555555555",
            name = "Savings",
            question = "How much did you save?",
            description = "Save twice a week.",
            frequency = Frequency(2, 7),
            color = 12,
            position = 4,
            type = HabitType.NUMERICAL,
            targetType = NumericalHabitType.AT_LEAST,
            targetValue = 5.0,
            unit = "k",
        )
        h.originalEntries.add(Entry(today, 5000))
        h.originalEntries.add(Entry(today.minus(2), 3000))
        h.originalEntries.add(Entry(today.minus(5), 10000, "bonus"))
        h.originalEntries.add(Entry(today.minus(8), 0))
        h.originalEntries.add(Entry(today.minus(10), Entry.SKIP))
        h.originalEntries.add(Entry(today.minus(12), 7000))
        h.originalEntries.add(Entry(today.minus(15), 5000))
        h.originalEntries.add(Entry(today.minus(18), 2000))
        h.originalEntries.add(Entry(today.minus(20), 5000))
        h.originalEntries.add(Entry(today.minus(25), 6000))
        h.originalEntries.add(Entry(today.minus(30), 4000))
        h.originalEntries.add(Entry(today.minus(35), Entry.SKIP))
        h.originalEntries.add(Entry(today.minus(40), 5000))
        return h
    }

    private fun habit(
        uuid: String,
        name: String,
        question: String = "",
        description: String = "",
        frequency: Frequency = Frequency(1, 1),
        color: Int = 8,
        position: Int = 0,
        type: HabitType = HabitType.YES_NO,
        targetType: NumericalHabitType = NumericalHabitType.AT_LEAST,
        targetValue: Double = 0.0,
        unit: String = "",
        reminder: Reminder? = null,
    ): Habit = Habit(
        color = PaletteColor(color),
        description = description,
        frequency = frequency,
        isArchived = false,
        name = name,
        position = position,
        question = question,
        reminder = reminder,
        targetType = targetType,
        targetValue = targetValue,
        type = type,
        unit = unit,
        uuid = uuid,
        computedEntries = EntryList(),
        originalEntries = EntryList(),
        scores = ScoreList(),
        streaks = StreakList(),
    )

    private fun buildFixtureJson(habits: List<Habit>, today: Timestamp): String {
        val habitObjects = habits.map { habit ->
            val oldest = habit.computedEntries.getKnown().lastOrNull()?.timestamp ?: today
            val scoreValues = habit.scores.getByInterval(oldest, today.plus(30))
            val bestStreaks = habit.streaks.getBest(10)
            val overview = OverviewCardPresenter.buildState(habit, theme)
            val frequency = FrequencyCardPresenter.buildState(
                habit,
                Calendar.SUNDAY,
                theme,
            )
            val history = HistoryCardPresenter.buildState(habit, DayOfWeek.SUNDAY, theme)
            val todayEntries = habit.computedEntries.getByInterval(oldest, today)

            obj(
                "input" to obj(
                    "uuid" to str(habit.uuid ?: ""),
                    "name" to str(habit.name),
                    "question" to str(habit.question),
                    "description" to str(habit.description),
                    "freq_num" to habit.frequency.numerator.toString(),
                    "freq_den" to habit.frequency.denominator.toString(),
                    "color" to habit.color.paletteIndex.toString(),
                    "position" to habit.position.toString(),
                    "archived" to habit.isArchived.toString(),
                    "type" to habit.type.value.toString(),
                    "target_type" to habit.targetType.value.toString(),
                    "target_value" to num(habit.targetValue),
                    "unit" to str(habit.unit),
                    "reminder" to (
                        habit.reminder?.let { reminder ->
                            obj(
                                "hour" to reminder.hour.toString(),
                                "minute" to reminder.minute.toString(),
                                "days_bitmask" to reminder.days.toInteger().toString(),
                            )
                        } ?: "null"
                    ),
                    "entries" to arr(
                        habit.originalEntries.getKnown().map { entry ->
                            obj(
                                "date" to str(iso(entry.timestamp)),
                                "value" to entry.value.toString(),
                                "notes" to str(entry.notes),
                            )
                        },
                    ),
                ),
                "computed_entries" to arr(
                    habit.computedEntries.getKnown().map { entry ->
                        obj(
                            "date" to str(iso(entry.timestamp)),
                            "value" to entry.value.toString(),
                            "notes" to str(entry.notes),
                        )
                    },
                ),
                "scores" to arr(
                    scoreValues.map { score ->
                        obj(
                            "date" to str(iso(score.timestamp)),
                            "value" to num(score.value),
                        )
                    },
                ),
                "best_streaks" to arr(
                    bestStreaks.map { streak ->
                        obj(
                            "start" to str(iso(streak.start)),
                            "end" to str(iso(streak.end)),
                            "length" to streak.length.toString(),
                        )
                    },
                ),
                "overview" to obj(
                    "score_today" to num(overview.scoreToday.toDouble()),
                    "score_month_diff" to num(overview.scoreMonthDiff.toDouble()),
                    "score_year_diff" to num(overview.scoreYearDiff.toDouble()),
                    "total_count" to overview.totalCount.toString(),
                ),
                "target_sunday" to targetJson(habit, Calendar.SUNDAY),
                "target_monday" to targetJson(habit, Calendar.MONDAY),
                "scores_default" to scoreCardJson(habit, Calendar.SUNDAY, 2),
                "scores_week_sunday" to scoreCardJson(habit, Calendar.SUNDAY, 1),
                "scores_week_monday" to scoreCardJson(habit, Calendar.MONDAY, 1),
                "frequency" to obj(
                    "first_weekday_java_number" to Calendar.SUNDAY.toString(),
                    "months" to arr(
                        frequency.frequency.entries
                            .sortedByDescending { it.key.unixTime }
                            .map { (monthStart, counts) ->
                                obj(
                                    "month_start" to str(iso(monthStart)),
                                    "counts" to arr(counts.map { it.toString() }),
                                )
                            },
                    ),
                ),
                "history" to obj(
                    "today" to str(isoLocal(history.today)),
                    "oldest_date" to str(iso(oldest)),
                    "default_square" to str(history.defaultSquare.name),
                    "series" to arr(
                        todayEntries.mapIndexed { index, entry ->
                            obj(
                                "date" to str(iso(entry.timestamp)),
                                "square" to str(history.series[index].name),
                                "has_notes" to history.notesIndicators[index].toString(),
                            )
                        },
                    ),
                ),
                "bar_sunday" to barJson(habit, Calendar.SUNDAY),
                "bar_monday" to barJson(habit, Calendar.MONDAY),
            )
        }

        return obj(
            "generated_by" to str("LoopStatsGoldenTest (Loop Kotlin jvmTest)"),
            "today" to str(iso(today)),
            "fixed_local_time_ms" to FIXED_LOCAL_TIME.toString(),
            "first_weekday_sunday_java_number" to Calendar.SUNDAY.toString(),
            "first_weekday_monday_java_number" to Calendar.MONDAY.toString(),
            "score_bucket_index" to "2",
            "habits" to arr(habitObjects),
        )
    }

    private fun targetJson(habit: Habit, firstWeekday: Int): String {
        val state = TargetCardPresenter.buildState(habit, firstWeekday, theme)
        return obj(
            "values" to arr(state.values.map { num(it) }),
            "targets" to arr(state.targets.map { num(it) }),
            "intervals" to arr(state.intervals.map { it.toString() }),
        )
    }

    private fun scoreCardJson(
        habit: Habit,
        firstWeekday: Int,
        spinner: Int,
    ): String {
        val state = ScoreCardPresenter.buildState(
            habit,
            firstWeekday,
            spinner,
            theme,
        )
        return obj(
            "bucket_size" to state.bucketSize.toString(),
            "spinner_position" to state.spinnerPosition.toString(),
            "scores" to arr(
                state.scores.map { score ->
                    obj(
                        "date" to str(iso(score.timestamp)),
                        "value" to num(score.value),
                    )
                },
            ),
        )
    }

    private fun barJson(habit: Habit, firstWeekday: Int): String {
        val state = BarCardPresenter.buildState(
            habit,
            firstWeekday,
            0,
            0,
            theme,
        )
        return obj(
            "bucket_size" to state.bucketSize.toString(),
            "is_numerical" to state.isNumerical.toString(),
            "entries" to arr(
                state.entries.map { entry ->
                    obj(
                        "start_date" to str(iso(entry.timestamp)),
                        "value" to entry.value.toString(),
                    )
                },
            ),
        )
    }

    private fun findRepoRoot(): File {
        var dir = File(System.getProperty("user.dir") ?: ".").absoluteFile
        while (true) {
            if (File(dir, "mcp-server").isDirectory) return dir
            val parent = dir.parentFile ?: break
            if (parent == dir) break
            dir = parent
        }
        throw IllegalStateException(
            "Could not find repository root containing mcp-server from " +
                File("").absolutePath,
        )
    }

    private fun iso(ts: Timestamp): String = isoLocal(ts.toLocalDate())

    private fun isoLocal(d: LocalDate): String = String.format(
        Locale.US,
        "%04d-%02d-%02d",
        d.year,
        d.month,
        d.day,
    )

    private fun str(value: String): String = buildString {
        append('"')
        for (ch in value) {
            when (ch) {
                '"' -> append("\\\"")
                '\\' -> append("\\\\")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> {
                    if (ch.code < 0x20) {
                        append(String.format(Locale.US, "\\u%04x", ch.code))
                    } else {
                        append(ch)
                    }
                }
            }
        }
        append('"')
    }

    private fun num(value: Double): String {
        require(value.isFinite()) { "JSON cannot encode $value" }
        return java.lang.Double.toString(value)
    }

    private fun arr(items: List<String>): String = items.joinToString(",", "[", "]")

    private fun obj(vararg pairs: Pair<String, String>): String = pairs.joinToString(
        ",",
        "{",
        "}",
    ) { (key, value) -> "${str(key)}:$value" }

    companion object {
        private const val FIXED_LOCAL_TIME = 1422172800000L // 2015-01-25 08:00 UTC
    }
}
