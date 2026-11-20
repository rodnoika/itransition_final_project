// Dataflow Gen2: df_worldbank_gdp
// Destination: Lakehouse lh_mobility, table bronze_worldbank_gdp, update method Replace.
// Connection: Web, anonymous. RelativePath/Query keep the source static so scheduled refresh works.
let
    Countries = {"USA", "EMU"},   // EMU = Euro area aggregate
    GetPage = (country as text, page as number) as list =>
        Json.Document(
            Web.Contents(
                "https://api.worldbank.org",
                [
                    RelativePath = "v2/country/" & country & "/indicator/NY.GDP.MKTP.CD",
                    Query = [format = "json", per_page = "100", page = Text.From(page)]
                ]
            )
        ),
    GetCountry = (country as text) as list =>
        let
            First = GetPage(country, 1),
            Pages = First{0}[pages],
            Rows = List.Combine(
                {First{1}} & List.Transform(List.Numbers(2, Pages - 1), each GetPage(country, _){1})
            )
        in
            Rows,
    Records = List.Combine(List.Transform(Countries, GetCountry)),
    Table = Table.FromRecords(
        List.Transform(
            Records,
            each [
                country_code = [countryiso3code],
                country_name = [country][value],
                year = Number.FromText([date]),
                gdp_usd = [value]
            ]
        )
    ),
    Typed = Table.TransformColumnTypes(
        Table,
        {{"country_code", type text}, {"country_name", type text}, {"year", Int64.Type}, {"gdp_usd", type number}}
    )
in
    Typed
