// Dataflow Gen2: df_ecb_fx
// Destination: Lakehouse lh_mobility, table bronze_ecb_fx, update method Replace.
// ECB reference rate EXR.D.USD.EUR.SP00.A = US dollars per 1 euro, published on TARGET business days.
// Starts one month before the analysis window so the first weekend days can carry a rate forward.
let
    WindowStart = #date(2024, 10, 1),
    StartPeriod = Date.ToText(Date.AddMonths(WindowStart, -1), "yyyy-MM-dd"),
    Source = Csv.Document(
        Web.Contents(
            "https://data-api.ecb.europa.eu",
            [
                RelativePath = "service/data/EXR/D.USD.EUR.SP00.A",
                Query = [format = "csvdata", startPeriod = StartPeriod]
            ]
        ),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]
    ),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    Selected = Table.SelectColumns(Promoted, {"TIME_PERIOD", "OBS_VALUE"}),
    Renamed = Table.RenameColumns(Selected, {{"TIME_PERIOD", "rate_date"}, {"OBS_VALUE", "usd_per_eur"}}),
    NonEmpty = Table.SelectRows(Renamed, each [usd_per_eur] <> null and [usd_per_eur] <> ""),
    Typed = Table.TransformColumnTypes(NonEmpty, {{"rate_date", type date}, {"usd_per_eur", type number}}, "en-US")
in
    Typed
