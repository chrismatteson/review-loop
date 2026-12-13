# Definition of done

- `format_price` accepts `int`, `float` and `Decimal` amounts.
- Amounts are rounded half-up to whole cents (`Decimal("2.675")` gives `$2.68`).
- Existing output is unchanged: thousands separators, `-$5.00` for negatives.
- Tests cover Decimal input and half-up rounding.
