#include "I2cMaster.h"
#include "string.h"
#include "pico/time.h"

// Why I2C has a timeout when the other interfaces don't:
// SDA and SCL are open-drain and shared, so any device can hold them low.
// A device stretches the clock by holding SCL low while it is busy, and a
// device reset in the middle of a read can hold SDA low for good. With the
// _blocking calls a stuck bus hung the whole firmware, USB included, until
// the board was unplugged. SPI, UART, WS2812 and I2S are clocked by the Pico
// and the far end can't stall them, so their blocking calls always finish.
//
// Time allowed for each byte, on top of the byte itself. 50 ms covers slow
// devices that stretch the clock for milliseconds (EEPROM writes, sensor
// conversions) and still fails long before a host gives up. The limit is per
// byte, so a stuck bus fails in about 50 ms whatever the transfer length.
// After a timeout the bus is cleared (recoverBus) and the command returns NOK.
static const uint I2C_CLOCK_STRETCH_US = 50000;

I2CMaster::I2CMaster(uint8_t i2cIndex, uint streamBufferSize = 512)
    : StreamedInterface(streamBufferSize),
      _i2cInst(i2cIndex == 0 ? i2c0 : i2c1),
      _sdaGP(i2cIndex == 0 ? U2IF_I2C0_SDA : U2IF_I2C1_SDA),
      _sclGP(i2cIndex == 0 ? U2IF_I2C0_SCL : U2IF_I2C1_SCL),
      _currentStreamAddress(0),
      _baudrate(100000) {

}

I2CMaster::~I2CMaster() {

}

uint8_t I2CMaster::getInstIndex() {
    return static_cast<uint8_t>(i2c_hw_index(_i2cInst));
}

CmdStatus I2CMaster::process(uint8_t const *cmd, uint8_t response[64]) {
    CmdStatus status = CmdStatus::NOT_CONCERNED;
    const uint i2cIndex = getInstIndex();

    if(cmd[0] == (Report::ID::I2C0_INIT + i2cIndex * Report::ID::I2C0_I2C1_OFFSET)) {
        status = init(cmd);
    } else if(cmd[0] == (Report::ID::I2C0_DEINIT + i2cIndex * Report::ID::I2C0_I2C1_OFFSET) ) {
        status = deInit();
    } else if(cmd[0] == (Report::ID::I2C0_WRITE + i2cIndex * Report::ID::I2C0_I2C1_OFFSET)) {
        status = write(cmd);
    } else if(cmd[0] == (Report::ID::I2C0_READ + i2cIndex * Report::ID::I2C0_I2C1_OFFSET)) {
        status = read(cmd, response);
    } else if(cmd[0] == (Report::ID::I2C0_WRITE_FROM_UART + i2cIndex * Report::ID::I2C0_I2C1_OFFSET)) {
        status = writeFromUart(cmd);
    }

    return status;
}

CmdStatus I2CMaster::task(uint8_t response[64]) {
    if(_totalRemainingBytesToSend == 0)
        return CmdStatus::NOT_CONCERNED;

    bool error = false;
    StreamBuffer &buf =  getBuffer();
    while(_totalRemainingBytesToSend > 0 && streamRxAvailableSize() && !error){
        streamRxRead();
        uint nbBytes = std::min(_totalRemainingBytesToSend, buf.size());
        bool noStop = (_totalRemainingBytesToSend - nbBytes) > 0;

        int nbWritten = i2c_write_timeout_per_char_us(
            _i2cInst,
            _currentStreamAddress, // addr
            buf.getDataPtr8(), //src
            nbBytes, //len
            noStop,
            charTimeoutUs()
        );
        _i2cInst->restart_on_next = 0;

        if(!checkResult(nbWritten, nbBytes)) {
            error = true;
        } else {
            _totalRemainingBytesToSend -= static_cast<uint>(nbWritten);
        }
        buf.setSize(0);

        break; // break ou pas ? est ce qu'on essaye de tout envoyer sans redonner la main a l'event loop ou on fait le contraire ?
    }

    if(error || _totalRemainingBytesToSend == 0) {
        _totalRemainingBytesToSend = 0;
        _currentStreamAddress = 0;
        response[0] = Report::ID::I2C0_WRITE_FROM_UART + (getInstIndex() * 0x10);
        //memset(&response[2], 0, 62);
        _i2cInst->restart_on_next = 1;
        return error ? CmdStatus::NOK : CmdStatus::OK;
    }
    return CmdStatus::NOT_FINISHED;
}

CmdStatus I2CMaster::init(uint8_t const *cmd) {
    uint32_t baudrate = convertBytesToUInt32(&cmd[2]);
    //printf("i2c baudrate %d kbaud %d %d %d\n", baudrate, report[2], report[3], sizeof(int));
    _baudrate = baudrate ? baudrate : 100000;
    i2c_init(_i2cInst, _baudrate);
    gpio_set_function(_sdaGP, GPIO_FUNC_I2C);
    gpio_set_function(_sclGP, GPIO_FUNC_I2C);
    if(cmd[1]) {
        gpio_pull_up(_sdaGP);
        gpio_pull_up(_sclGP);
    }
    setInterfaceState(InterfaceState::INTIALIZED);
    return CmdStatus::OK;
}

CmdStatus I2CMaster::deInit() {
    i2c_deinit(_i2cInst);
    gpio_disable_pulls(_sdaGP);
    gpio_disable_pulls(_sclGP);
    setInterfaceState(InterfaceState::NOT_INITIALIZED);
    return CmdStatus::OK;
}



CmdStatus I2CMaster::write(const uint8_t *cmd){
    uint nbytes = convertBytesToUInt32(&cmd[3]);
    //printf("i2c write addr=%d size=%d => ", report[1], nbytes);
    
    bool noStop = cmd[2] == 0x01 ? false : true;
    bool over = false;
    if(nbytes > (HID_CMD_SIZE - 7)) {
        noStop = true;
        nbytes = HID_CMD_SIZE - 7;
        over = true;
    }
    
    /*for(int it = 0; it < nbytes; it++) 
    {  
        printf("0x%02x ", report[4 + it]);
    }*/

    int nbWritten = i2c_write_timeout_per_char_us(
        _i2cInst,
        cmd[1], // addr
        cmd + 7, //src
        nbytes, //len
        noStop,
        charTimeoutUs()
    );
    //printf("i2c write res=%d\n", nbWritten);
    if(!checkResult(nbWritten, nbytes))
        return CmdStatus::NOK;
    if(over)
        _i2cInst->restart_on_next = 0;
    return CmdStatus::OK;
}

CmdStatus I2CMaster::read(const uint8_t *report, uint8_t *ret){
    //printf("i2c read addr=%d size=%d\n", report[1], report[3]);
    int nbRead = i2c_read_timeout_per_char_us(
        _i2cInst,
        report[1], // addr
        ret + 2, //dst
        report[3], //len
        report[2] == 0x01 ? false : true,
        charTimeoutUs()
    );
    /*printf("i2c read res=%d", nbRead);
    if(nbRead > 0) {
        printf(" => ");
        for(int it = 0; it < nbRead; it++) 
        {  
            printf("0x%02x ", ret[2+it]);
        }
    }
    printf("\n");*/
    if(!checkResult(nbRead, report[3]))
        return CmdStatus::NOK;
    return CmdStatus::OK;
}

CmdStatus I2CMaster::writeFromUart(const uint8_t *cmd){
    flushStreamRx();
    _totalRemainingBytesToSend = convertBytesToUInt32(&cmd[2]);
    _currentStreamAddress = cmd[1];
    return CmdStatus::OK;
}

uint I2CMaster::charTimeoutUs() const {
    // 9 clocks per byte (8 data bits and the ACK).
    return 9u * 1000000u / _baudrate + I2C_CLOCK_STRETCH_US;
}

// True when the transfer moved the expected number of bytes. After a timeout
// the I2C block is left mid-transfer, so reset it and free the bus.
bool I2CMaster::checkResult(int result, uint expected) {
    if(result == PICO_ERROR_TIMEOUT)
        recoverBus();
    return result >= 0 && static_cast<uint>(result) == expected;
}

// Reset the I2C block, then clock SCL until a device holding SDA low lets go
// (at most 9 clocks, as in the I2C spec's bus clear), and send a STOP.
// The lines are driven open-drain: low as outputs, released as inputs.
void I2CMaster::recoverBus() {
    const uint halfPeriodUs = 5; // about 100 kHz
    i2c_deinit(_i2cInst);

    gpio_init(_sdaGP); // SIO input, output level 0
    gpio_init(_sclGP);
    for(int it = 0; it < 9 && !gpio_get(_sdaGP); it++) {
        gpio_set_dir(_sclGP, GPIO_OUT);
        sleep_us(halfPeriodUs);
        gpio_set_dir(_sclGP, GPIO_IN);
        sleep_us(halfPeriodUs);
    }
    // STOP: SDA goes high while SCL is high.
    gpio_set_dir(_sdaGP, GPIO_OUT);
    sleep_us(halfPeriodUs);
    gpio_set_dir(_sdaGP, GPIO_IN);
    sleep_us(halfPeriodUs);

    i2c_init(_i2cInst, _baudrate);
    gpio_set_function(_sdaGP, GPIO_FUNC_I2C);
    gpio_set_function(_sclGP, GPIO_FUNC_I2C);
}
