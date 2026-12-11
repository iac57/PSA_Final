[README (1).md](https://github.com/user-attachments/files/36197743/README.1.md)
# General Repo Contents

## Source Code

The repo contains the source code for the project. This code must be used in conjunction with the MATPOWER files in the data folder to recreate the results of our power flow analysis.

Our results are summarized in `contingency_summary.csv`. This table includes the study year, season, project configuration, outage category and element IDs, convergence or islanding status, disconnected MW, voltage extrema, maximum branch loading, and limit violations. Pre-project, as-requested, and mitigated runs are labeled and for mitigated runs, the settings or equipment changed and the resulting values are recorded.

All results were obtained using `power_flow_visualizer.jl` and the created local host site. These results can be recreated on a case by case basis by loading the MATPOWER files into the power flow visualizer site.

## Data

The file titled `data` contains the MATPOWER (`.m`) files and power flow audit (`.csv`) files used for our report. Each `.csv` file is labeled with the following naming convention:

```
YYYY_SEASON_C###_BAT#_MIT#
```

Here `YYYY` represents the year, `BAT` represents the status of the battery (0 or 1), and `MIT` represents the mitigation status (0 or 1). `C###` represents the contingency number, as assigned in the [table below](#contingency-codes).

A similar naming convention is used for the MATPOWER files; however, the `BAT#` is omitted unless there are changes in the mitigation strategy that require changes to the file. If no such changes were necessary, the results can be confirmed by loading the MATPOWER file and changing the assignment preset in the "proposed POI facility interconnection" window.

## Python Code to Generate `contingency_summary.csv`

*Note: This code was written with ChatGPT and verified against tables filled in by hand.*

### To Run the Script

1. Navigate to the folder in which `contingency_summary.py` is located. The computer must have Python installed and the data files must all be stored in a folder called `data`, which must be located inside the folder in which `contingency_summary.py` is located.
2. Enter the following in the terminal window of a computer:

   ```bash
   python3 contingency_summary.py data --n 10 --include-p0 --output contingency_summary.csv
   ```

### Input Argument Interpretations

- `--n 10` gives the total number of contingencies.
- `--include-p0` starts the contingency counter from zero (i.e. we ran an intact case).
- `--output contingency_summary.csv` dictates the name of the output CSV file.

## Contingency Codes

| C Code | Contingency |
|--------|-------------|
| C000 | P0 |
| C001 | P1 - 27 Gen 1 |
| C002 | P1 - 27 Gen 2 |
| C003 | P1 - 29-27 |
| C004 | P1 - 29-30 |
| C005 | P1 - 29-32 |
| C006 | P2 |
| C007 | P3 - Single |
| C008 | P3 - Double |
| C009 | P6 - Single |
| C010 | P6 - Double |
