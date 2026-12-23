const TIME = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit' })
const TIME_SECONDS = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit', second: '2-digit' })

export const clockTime = (seconds: number) => TIME.format(new Date(seconds * 1000))
export const clockTimeSeconds = (seconds: number) => TIME_SECONDS.format(new Date(seconds * 1000))
