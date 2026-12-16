# Data folder

Put the NHAMCS emergency department data files here. They are not included in the repository.

**Owner:** National Center for Health Statistics (NCHS), US Centers for Disease Control and Prevention (CDC).

**Download page:** https://ftp.cdc.gov/pub/Health_Statistics/NCHS/dataset_documentation/nhamcs/stata/

1. Download these five files:

| Year | File to download |
|---|---|
| 2018 | `ED2018-stata.zip` |
| 2019 | `ED2019-stata.zip` |
| 2020 | `ed2020-stata.zip` |
| 2021 | `ed2021-stata.zip` |
| 2022 | `ed2022-stata.zip` |

2. Unzip each one and rename the `.dta` file inside like this:

```
data/ED2018.dta
data/ED2019.dta
data/ED2020.dta
data/ED2021.dta
data/ED2022.dta
```

**Rules from NCHS:** use the data only for statistical analysis, do not try to find out who a patient or hospital is, and
do not link the data with other data that could identify people.
