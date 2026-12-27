-- Runs once, when the database volume is empty.
CREATE TABLE customers (
    id         serial PRIMARY KEY,
    name       text NOT NULL,
    email      text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE invoices (
    id          serial PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES customers (id),
    amount      numeric(10, 2) NOT NULL,
    status      text NOT NULL CHECK (status IN ('draft', 'sent', 'paid')),
    issued_on   date NOT NULL
);

INSERT INTO customers (name, email) VALUES
    ('Asha Rao', 'asha@example.test'),
    ('Zoë Müller', 'zoe@example.test'),
    ('Liam O''Brien', 'liam@example.test'),
    ('Mei Tanaka', 'mei@example.test');

INSERT INTO invoices (customer_id, amount, status, issued_on)
SELECT 1 + n % 4, 25 + n * 7.35, (ARRAY['draft', 'sent', 'paid'])[1 + n % 3], date '2026-09-01' + n
FROM generate_series(1, 100) AS n;
