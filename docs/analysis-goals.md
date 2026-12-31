# DART analysis goals and ideas

We want to know where DART services lose time, how disruption travels through the network, how quickly service recovers and what passengers experience while they wait.

Use the IDs below to refer to ideas across threads. Keep them stable when adding ideas or linking results. These are questions to investigate. See [existing work](#existing-work) for findings so far.

## First comparison

Pick an ordinary weekday morning and a disrupted one with comparable timetables and good coverage. Start southbound from Howth and Malahide through Connolly. Align the branches at Howth Junction and use the same scales on both days.

1. Draw each train's path through the stations, coloured by lateness (D01).
2. Colour the same paths by minutes lost or recovered since the previous stop (D02).
3. Underneath, plot the gaps between departures at Killester against the scheduled gaps (D12).

Look for successive trains first losing time near Connolly, then Clontarf Road, then Killester. That pattern would suggest a queue spreading backwards while individual late trains carry delay south.

## Where and when do trains lose time?

- **D01 — A day on the line.** Draw a stringline diagram with time across the page, stations spaced by track distance vertically and one line per train. Overlay the timetable and colour reported movements by lateness. Also try a map replay with dots for reported positions, marking stale updates.
- **D02 — Where does lateness build up or fall away?** Put stations on the horizontal axis. Plot arrival lateness at each stop alongside the change since the previous stop. Map segments by minutes lost or recovered. Split running time from dwell where both timestamps are usable.
- **D03 — Is there a daily rhythm?** Make an hour-by-weekday heatmap of the share over three minutes late. Plot median, p90, p95 and worst validated delay alongside sample counts. Rank recurring timetable slots by how often they run late across comparable days.
- **D04 — Which sections are fast or unpredictable?** Compare actual and scheduled running time from departure to next arrival, in seconds and percentage terms. Compare Malahide–Portmarnock with Kilbarrack–Howth Junction. Use track distance for average speed.
- **D05 — Do trains spend longer at the platform after a long gap?** Compare dwell against scheduled dwell by station, incoming lateness and gap to the previous train. Check whether a longer dwell widens the gap further.

## How does disruption spread and clear?

- **D06 — How far and how fast does a queue spread?** Make a station-by-time heatmap for each direction. Track when unusual time loss first appears and subsides at successive stations. Leave gaps where observations are missing.
- **D07 — Does delay build faster than it clears?** At each snapshot sum positive lateness once per active train and count late trains. Compare the whole line, north of Killester and Killester–Connolly. Measure rise rate, peak, time to halve the excess above the usual level and sustained return to normal. Compare peak and off-peak episodes.
- **D08 — Can a late train make up time?** Group trains by lateness at origin or Raheny. At each later stop estimate the chance of being within two minutes of schedule. Identify where recovery happens most often.
- **D09 — How much space protects the following train?** When one train loses time, measure time lost by the next few trains on the same stretch. Group by the gap before the disruption and compare with ordinary runs.
- **D10 — Which services affect each other?** Check whether Howth and Malahide trains swap order at the merge, whether delay grows on the approach to Connolly and whether late southbound runs coincide with late northbound departures at Greystones. Include other services where coverage permits.
- **D11 — Does delay survive a turnaround?** At Bray, Howth and Malahide compare incoming lateness with the next plausible return departure, grouped by scheduled turnaround time. Flag uncertain trainset matches.

For D07, a corridor can clear as late trains leave it. Follow the same trains in D08 to see whether they recovered. The area under a curve of summed lateness has units of train-minutes × minutes. To count newly lost minutes, sum positive changes in lateness and record recovered minutes separately.

## What does a passenger experience?

- **D12 — How much extra waiting does bunching cause?** For passengers arriving at random, calculate mean wait as the sum of squared gaps divided by twice the sum of gaps. Subtract the same measure for scheduled gaps. Compare passengers who can use either branch with those who need Howth.
- **D13 — When should I reach the station to make a 9 am meeting?** Replay platform arrival times for journeys such as Raheny to Grand Canal Dock. Include the wait for a usable train. Find the latest platform arrival that works on 95% of comparable mornings once enough days are available.
- **D14 — How long can a train be three minutes away?** Track consecutive forecasts showing two to four minutes remaining. When the feed first says five minutes, measure the wait until reported arrival. Compare forecast errors at 5, 10, 20 and 30 minutes by station.
- **D15 — Which journeys disappear or finish early?** Match the applicable timetable to observed stops. Separate confirmed cancellations and short workings from missing observations. Examine gaps and recovery around confirmed changes.

## Other comparisons

- **D16 — Reporting quality.** Map automatic arrival and departure flags, missing events and frozen positions. Check unusual timings at Woodbrook and nearby stops before interpreting speed or dwell outliers.
- **D17 — Weather and special days.** Compare similar services on wet, windy and dry days, and separate holidays or altered timetables. Look for changes in running time, dwell and the longest delays.

Across questions, split by direction, branch, origin–destination pair, stopping pattern, corridor, weekday, time of day, starting lateness and preceding gap. Record the timetable version and whether each observation represents a stop, train, passenger arrival or day.

## Existing work

- [Movement and delay explorer](../README.md#interactive-movement-and-delay-explorer)
- [Trial timing and quality review](dart-trial-quality.md#timing-quality-and-initial-analysis)
- [Prediction and recovery analysis](daily-reporting.md#prediction-and-recovery-analysis)
- [Timetable coverage audit](timetable-coverage-audit.md)
