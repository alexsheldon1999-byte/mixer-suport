alter table if exists bot_prod.ticket_messages
    add column if not exists text text;
