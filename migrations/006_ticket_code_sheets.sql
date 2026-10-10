-- Human-friendly ticket code + Google Sheets row number for the ticket log.

ALTER TABLE tickets ADD COLUMN ticket_code TEXT;
ALTER TABLE tickets ADD COLUMN sheets_row INTEGER;
