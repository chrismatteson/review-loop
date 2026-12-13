# Definition of done

- A negative `MAX_ITEMS` gives the default limit.
- A non-numeric `MAX_ITEMS` still gives the default limit, as before.
- Existing behaviour (unset gives the default, a valid number is used) is unchanged.
- Tests cover the negative case.
